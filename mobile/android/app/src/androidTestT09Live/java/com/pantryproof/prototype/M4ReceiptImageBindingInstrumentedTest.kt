package com.pantryproof.prototype

import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Build
import android.os.Bundle
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.pantryproof.prototype.image.ReceiptCrop
import com.pantryproof.prototype.image.SelectedImageSnapshotEncoder
import java.io.File
import java.security.MessageDigest
import org.junit.Test
import org.junit.runner.RunWith

/** Report only the hashes and dimensions needed to approve an offline full-frame upload. */
@RunWith(AndroidJUnit4::class)
class M4ReceiptImageBindingInstrumentedTest {
    @Test
    fun recordFullFrameBinding() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val app = instrumentation.targetContext
        val input = File(app.cacheDir, "m4-receipt-a-input")
        try {
            val encoder = SelectedImageSnapshotEncoder(app.contentResolver)
            val original = encoder.readOriginal(Uri.fromFile(input))
            try {
                val upload = encoder.encodeBytes(original, ReceiptCrop.FULL)
                try {
                    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                    BitmapFactory.decodeByteArray(upload, 0, upload.size, bounds)
                    val apkDigest = MessageDigest.getInstance("SHA-256")
                    File(app.applicationInfo.sourceDir).inputStream().use { stream ->
                        val buffer = ByteArray(65536)
                        while (true) {
                            val size = stream.read(buffer)
                            if (size < 0) break
                            apkDigest.update(buffer, 0, size)
                        }
                    }
                    instrumentation.sendStatus(2, Bundle().apply {
                        putString("mode", "T09_LIVE_FULL_FRAME_PNG")
                        putString("source_sha256", sha256(original))
                        putString("png_sha256", sha256(upload))
                        putString("width", bounds.outWidth.toString())
                        putString("height", bounds.outHeight.toString())
                        putString("apk_sha256", hex(apkDigest.digest()))
                        putString("device_fingerprint", Build.FINGERPRINT)
                    })
                } finally {
                    upload.fill(0)
                }
            } finally {
                original.fill(0)
            }
        } finally {
            check(!input.exists() || input.delete()) { "Private staging input cleanup unconfirmed" }
        }
    }

    private fun sha256(bytes: ByteArray) = hex(MessageDigest.getInstance("SHA-256").digest(bytes))

    private fun hex(bytes: ByteArray) = bytes.joinToString("") { "%02x".format(it) }
}
