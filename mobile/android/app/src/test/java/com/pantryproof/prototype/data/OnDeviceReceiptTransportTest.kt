package com.pantryproof.prototype.data

import com.pantryproof.prototype.contract.v1.PresentationConsumerContext
import com.pantryproof.prototype.contract.v1.PresentationConsumerMode
import java.nio.ByteBuffer
import java.util.concurrent.CountDownLatch
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class OnDeviceReceiptTransportTest {
    private val request = ReceiptProcessingRequest(
        ReceiptProcessingRequest.Selection(ReceiptProcessingRequest.Owner(), "image"),
        ReceiptProcessingRequest.Submission(),
        PresentationConsumerContext("request", "image", PresentationConsumerMode.LIVE),
        10_000L,
    )

    @Test
    fun bindsThePreparedImageAndIdsToTheReviewOnAWorker() {
        val png = pngHeader()
        val original = png.copyOf()
        val review = "review".toByteArray()
        val caller = Thread.currentThread()
        val deliveries = LinkedBlockingQueue<ReceiptProcessingDelivery>()
        val backend = OnDeviceReceiptBackend { bytes, width, height, requestId, imageId, cancelled ->
            assertFalse(Thread.currentThread() === caller)
            assertArrayEquals(original, bytes)
            assertEquals(200, width)
            assertEquals(400, height)
            assertEquals("request", requestId)
            assertEquals("image", imageId)
            assertFalse(cancelled())
            review
        }
        transport(backend) { png }.use {
            it.submit(request, deliveries::add)
            val delivered = deliveries.poll(5, TimeUnit.SECONDS) as ReceiptProcessingDelivery.ReviewEnvelope
            assertEquals(200, delivered.width)
            assertEquals(400, delivered.height)
            assertArrayEquals("review".toByteArray(), delivered.body.takeBytes())
            assertTrue(png.all { byte -> byte == 0.toByte() })
            assertTrue(review.all { byte -> byte == 0.toByte() })
        }
    }

    @Test
    fun cancellationSuppressesTheResultAndKeepsInferenceSerial() {
        val started = CountDownLatch(1)
        val release = CountDownLatch(1)
        val wasCancelled = AtomicBoolean(false)
        val cancelledDeliveries = LinkedBlockingQueue<ReceiptProcessingDelivery>()
        val nextDeliveries = LinkedBlockingQueue<ReceiptProcessingDelivery>()
        val first = OnDeviceReceiptBackend { _, _, _, _, _, cancelled ->
            started.countDown()
            while (release.count > 0L) {
                try {
                    if (!release.await(5, TimeUnit.SECONDS)) break
                } catch (_: InterruptedException) {
                    // Model a native inference call that cannot be interrupted mid-operation.
                }
            }
            wasCancelled.set(cancelled())
            byteArrayOf(1)
        }
        transport(first, ::pngHeader).use { cancelled ->
            transport(OnDeviceReceiptBackend { _, _, _, _, _, _ -> byteArrayOf(2) }, ::pngHeader).use { next ->
                try {
                    val pending = cancelled.submit(request, cancelledDeliveries::add)
                    assertTrue(started.await(5, TimeUnit.SECONDS))
                    pending.cancel()
                    next.submit(request, nextDeliveries::add)
                    assertNull(nextDeliveries.poll(100, TimeUnit.MILLISECONDS))
                    release.countDown()
                    val review = nextDeliveries.poll(5, TimeUnit.SECONDS) as ReceiptProcessingDelivery.ReviewEnvelope
                    assertArrayEquals(byteArrayOf(2), review.body.takeBytes())
                    assertTrue(wasCancelled.get())
                    assertTrue(cancelledDeliveries.isEmpty())
                } finally {
                    release.countDown()
                }
            }
        }
    }

    @Test
    fun rejectsMalformedImagesAndMismatchedImageIdsBeforeInference() {
        val deliveries = LinkedBlockingQueue<ReceiptProcessingDelivery>()
        val backend = OnDeviceReceiptBackend { _, _, _, _, _, _ -> error("Unexpected inference") }
        transport(backend) { byteArrayOf(1) }.use {
            it.submit(request.copy(context = request.context.copy(expectedImageId = "different")), deliveries::add)
            assertEquals(ReceiptProcessingDelivery.ExecutionFailure, deliveries.poll(5, TimeUnit.SECONDS))
            it.submit(request, deliveries::add)
            assertEquals(ReceiptProcessingDelivery.ImageLimit, deliveries.poll(5, TimeUnit.SECONDS))
        }
    }

    private fun transport(backend: OnDeviceReceiptBackend, png: () -> ByteArray) = OnDeviceReceiptTransport(
        object : OnDeviceReceiptBackendProvider {
            override val receiptRecognitionBackend = backend
        },
        nowMillis = { 0L },
        preparedImage = png,
    )

    private fun pngHeader(): ByteArray = ByteBuffer.allocate(33)
        .put(byteArrayOf(-119, 80, 78, 71, 13, 10, 26, 10))
        .putInt(13).putInt(0x49484452).putInt(200).putInt(400).array()
}
