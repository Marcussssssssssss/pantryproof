package com.pantryproof.prototype.data

import com.pantryproof.prototype.contract.v1.PresentationConsumerContext

/** In-process descriptor. The selection and submission tokens use reference identity. */
internal data class ReceiptProcessingRequest(
    val selection: Selection,
    val submission: Submission,
    val context: PresentationConsumerContext,
    val deadlineElapsedMillis: Long? = null,
) {
    class Owner
    class Selection(val owner: Owner, val imageId: String)
    class Submission
}

internal sealed interface ReceiptProcessingDelivery {
    /** Snapshot the producer's bytes at handoff, before a worker can be delayed. */
    class Envelope(producerBuffer: ByteArray) : ReceiptProcessingDelivery {
        private var snapshot: ByteArray? = producerBuffer.copyOf()

        @Synchronized
        fun takeBytes(): ByteArray = checkNotNull(snapshot).also { snapshot = null }

        @Synchronized
        fun discard() {
            snapshot?.fill(0)
            snapshot = null
        }
    }

    class ReviewEnvelope(bytes: ByteArray, val width: Int, val height: Int) : ReceiptProcessingDelivery {
        val body = Envelope(bytes)
    }

    data class HttpRefusal(val status: Int) : ReceiptProcessingDelivery
    data object ProtocolFailure : ReceiptProcessingDelivery
    data object CompanionTrustFailure : ReceiptProcessingDelivery
    data object ImageLimit : ReceiptProcessingDelivery

    data object NoEnvelope : ReceiptProcessingDelivery
    data object ExecutionFailure : ReceiptProcessingDelivery
    data object TimedOut : ReceiptProcessingDelivery
}

/** Callbacks may be delayed or delivered after cancellation. Submitting must not block on I/O. */
internal fun interface ReceiptProcessingTransport {
    fun submit(
        request: ReceiptProcessingRequest,
        deliver: (ReceiptProcessingDelivery) -> Unit,
    ): Cancellation

    fun interface Cancellation {
        fun cancel()
    }
}

internal interface LiveReceiptProcessingTransport : ReceiptProcessingTransport, AutoCloseable

/** Limits for the same prepared image and review contract on either transport. */
internal object LiveReceiptProcessingLimits {
    const val TIMEOUT_MILLIS = 125_000L
    const val MAX_PNG_BYTES = 4_194_304
    private val pngSignature = byteArrayOf(-119, 80, 78, 71, 13, 10, 26, 10)

    fun pngDimensions(png: ByteArray): Pair<Int, Int>? {
        if (png.size !in 33..MAX_PNG_BYTES || !pngSignature.indices.all { png[it] == pngSignature[it] }) return null
        fun word(at: Int): Int = (0..3).fold(0) { value, index -> (value shl 8) or (png[at + index].toInt() and 255) }
        val width = word(16)
        val height = word(20)
        if (word(8) != 13 || word(12) != 0x49484452 || width !in 1..1600 || height !in 1..1600) return null
        return width to height
    }
}
