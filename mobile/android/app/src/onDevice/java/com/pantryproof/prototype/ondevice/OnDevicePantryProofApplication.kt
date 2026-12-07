package com.pantryproof.prototype.ondevice

import android.app.Application
import android.graphics.BitmapFactory
import android.os.Debug
import android.os.SystemClock
import android.util.Log
import com.pantryproof.embedded.EmbeddedReceiptReview
import com.pantryproof.prototype.BuildConfig
import com.pantryproof.prototype.data.OnDeviceReceiptBackend
import com.pantryproof.prototype.data.OnDeviceReceiptBackendProvider
import java.security.MessageDigest
import java.util.concurrent.Callable
import java.util.concurrent.CancellationException
import org.json.JSONObject

internal class OnDevicePantryProofApplication : Application(), OnDeviceReceiptBackendProvider {
    private val ocr by lazy { OnDeviceOcr(this) }
    private val review by lazy {
        EmbeddedReceiptReview(
            this,
            readProfile("row_repair_model.json"),
            readProfile("retailer_resources.json"),
            readProfile("receipt_pricecatcher_kl_v1.json"),
            BuildConfig.FROZEN_RECEIPT_VERIFICATION,
        )
    }

    override val receiptRecognitionBackend = OnDeviceReceiptBackend { png, width, height, requestId, imageId, cancelled ->
        val started = SystemClock.elapsedRealtime()
        if (cancelled()) throw CancellationException()
        val bitmap = requireNotNull(BitmapFactory.decodeByteArray(png, 0, png.size)) { "Unreadable prepared image" }
        val recognized = try {
            require(bitmap.width == width && bitmap.height == height) { "Prepared image dimensions changed" }
            JSONObject(ocr.recognize(bitmap, cancelled))
        } finally {
            bitmap.recycle()
        }
        val ocrElapsed = SystemClock.elapsedRealtime() - started
        if (cancelled()) throw CancellationException()
        val recognition = JSONObject()
            .put("width", width)
            .put("height", height)
            .put("image_sha256", sha256(png))
            .put("payload", recognized)
        val pipelineStarted = SystemClock.elapsedRealtime()
        val remaining = (120_000L - (pipelineStarted - started)).coerceAtLeast(1L)
        val response = review.process(png, requestId, imageId, recognition.toString(), Callable { cancelled() }, remaining)
        val finished = SystemClock.elapsedRealtime()
        val evidence = JSONObject(response.toString(Charsets.UTF_8)).getJSONObject("review")
        val memory = Debug.MemoryInfo().also { Debug.getMemoryInfo(it) }
        Log.i("PantryProofLocal", "receipt complete; regions=${recognized.getJSONArray("rec_polys").length()}, " +
            "policy=${evidence.getString("methodReadiness")}, pss_kib=${memory.totalPss}, " +
            "ocr_ms=$ocrElapsed, review_ms=${finished - pipelineStarted}, total_ms=${finished - started}, " +
            "frozen_verification=${BuildConfig.FROZEN_RECEIPT_VERIFICATION}")
        response
    }

    private fun readProfile(name: String): ByteArray = assets.open("receipt_runtime/$name").use { it.readBytes() }

    private fun sha256(data: ByteArray): String = MessageDigest.getInstance("SHA-256")
        .digest(data).joinToString("") { "%02x".format(it) }
}
