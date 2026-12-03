package com.pantryproof.prototype.data

import com.pantryproof.prototype.contract.review.ReceiptReviewV1Decoder
import com.pantryproof.prototype.contract.v1.PresentationConsumerMode
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.FutureTask
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit

/** The standalone application owns one reusable backend for its process. */
internal interface OnDeviceReceiptBackendProvider {
    val receiptRecognitionBackend: OnDeviceReceiptBackend
}

internal fun interface OnDeviceReceiptBackend {
    /** Takes a prepared PNG and returns the UTF-8 receipt review envelope for its exact frame. */
    fun process(
        png: ByteArray,
        width: Int,
        height: Int,
        requestId: String,
        imageId: String,
        isCancelled: () -> Boolean,
    ): ByteArray
}

/** Runs local inference independently of the Activity's image preparation and review workers. */
internal class OnDeviceReceiptTransport(
    private val provider: OnDeviceReceiptBackendProvider,
    private val nowMillis: () -> Long,
    private val preparedImage: () -> ByteArray,
) : LiveReceiptProcessingTransport {
    private val lock = Any()
    private var active: FutureTask<Unit>? = null
    private var closed = false

    override fun submit(
        request: ReceiptProcessingRequest,
        deliver: (ReceiptProcessingDelivery) -> Unit,
    ): ReceiptProcessingTransport.Cancellation {
        val deadline = request.deadlineElapsedMillis
        if (deadline == null || request.context.mode != PresentationConsumerMode.LIVE ||
            request.context.expectedImageId != request.selection.imageId
        ) {
            deliver(ReceiptProcessingDelivery.ExecutionFailure)
            return ReceiptProcessingTransport.Cancellation {}
        }

        lateinit var task: FutureTask<Unit>
        task = FutureTask {
            val outcome = recognize(request) { task.isCancelled || nowMillis() >= deadline }
            synchronized(lock) {
                if (active !== task) {
                    (outcome as? ReceiptProcessingDelivery.ReviewEnvelope)?.body?.discard()
                } else {
                    active = null
                    if (nowMillis() >= deadline) {
                        (outcome as? ReceiptProcessingDelivery.ReviewEnvelope)?.body?.discard()
                        deliver(ReceiptProcessingDelivery.TimedOut)
                    } else {
                        deliver(outcome)
                    }
                }
            }
        }
        val rejected = synchronized(lock) {
            when {
                closed || active != null -> ReceiptProcessingDelivery.ExecutionFailure
                nowMillis() >= deadline -> ReceiptProcessingDelivery.TimedOut
                else -> {
                    active = task
                    try {
                        worker.execute(task)
                        null
                    } catch (_: RejectedExecutionException) {
                        active = null
                        ReceiptProcessingDelivery.ExecutionFailure
                    }
                }
            }
        }
        rejected?.let(deliver)
        return ReceiptProcessingTransport.Cancellation { cancel(task) }
    }

    private fun recognize(
        request: ReceiptProcessingRequest,
        isCancelled: () -> Boolean,
    ): ReceiptProcessingDelivery {
        if (isCancelled()) return ReceiptProcessingDelivery.TimedOut
        val png = try {
            preparedImage()
        } catch (_: RuntimeException) {
            return ReceiptProcessingDelivery.ImageLimit
        }
        try {
            val (width, height) = LiveReceiptProcessingLimits.pngDimensions(png) ?: return ReceiptProcessingDelivery.ImageLimit
            val backend = provider.receiptRecognitionBackend
            if (isCancelled()) return ReceiptProcessingDelivery.TimedOut
            val response = backend.process(
                png, width, height, request.context.expectedRequestId, request.context.expectedImageId, isCancelled,
            )
            try {
                return when {
                    isCancelled() -> ReceiptProcessingDelivery.TimedOut
                    response.size !in 1..ReceiptReviewV1Decoder.MAX_BYTES -> ReceiptProcessingDelivery.ProtocolFailure
                    else -> ReceiptProcessingDelivery.ReviewEnvelope(response, width, height)
                }
            } finally {
                response.fill(0)
            }
        } catch (_: Exception) {
            return ReceiptProcessingDelivery.ExecutionFailure
        } catch (_: LinkageError) {
            return ReceiptProcessingDelivery.ExecutionFailure
        } finally {
            png.fill(0)
        }
    }

    private fun cancel(task: FutureTask<Unit>) {
        synchronized(lock) {
            if (active !== task) return
            active = null
            task.cancel(true)
            worker.remove(task)
        }
    }

    override fun close() {
        synchronized(lock) {
            closed = true
            active?.let(::cancel)
        }
    }

    private companion object {
        // Keep at most one request waiting for a cancelled native call to finish unwinding.
        val worker = ThreadPoolExecutor(0, 1, 30, TimeUnit.SECONDS, ArrayBlockingQueue(1)) { run ->
            Thread(run, "receipt-inference")
        }
    }
}
