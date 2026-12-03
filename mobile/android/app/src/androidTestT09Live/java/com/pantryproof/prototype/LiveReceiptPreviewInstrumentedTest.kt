package com.pantryproof.prototype

import android.app.Activity
import android.app.Instrumentation.ActivityResult
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.provider.MediaStore
import androidx.test.core.app.ActivityScenario
import androidx.test.espresso.Espresso.onView
import androidx.test.espresso.Espresso.pressBack
import androidx.test.espresso.action.ViewActions.click
import androidx.test.espresso.action.ViewActions.scrollTo
import androidx.test.espresso.assertion.ViewAssertions.doesNotExist
import androidx.test.espresso.assertion.ViewAssertions.matches
import androidx.test.espresso.intent.Intents
import androidx.test.espresso.intent.matcher.IntentMatchers.hasAction
import androidx.test.espresso.matcher.ViewMatchers.isDisplayed
import androidx.test.espresso.matcher.ViewMatchers.withId
import androidx.test.espresso.matcher.ViewMatchers.withText
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.pantryproof.prototype.data.CompanionPairingStore
import com.pantryproof.prototype.data.T09ProcessingConfig
import java.io.BufferedInputStream
import java.io.ByteArrayOutputStream
import java.io.DataInputStream
import java.io.File
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.SocketTimeoutException
import java.util.Locale
import java.util.concurrent.FutureTask
import java.util.concurrent.TimeUnit
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class LiveReceiptPreviewInstrumentedTest {
    @Test fun processWithoutCredentialOpensSetupAndKeepsSelectedPreview() = withSelectedImage {
        onView(withId(R.id.preview_process_selected)).perform(sageScrollTo(), click())
        onView(withText(R.string.receipt_processing_setup)).check(matches(isDisplayed()))
        onView(withId(R.id.selected_processing_start)).check(doesNotExist())
        pressBack()
        onView(withId(R.id.preview_selected_image)).check(matches(isDisplayed()))
        onView(withId(R.id.preview_process_selected)).check(matches(withText(R.string.t09_processing_action)))
    }

    @Test fun onePreviewTapSubmitsPreparedImageToLocalCompanion() {
        assumeTrue(T09ProcessingConfig.HOST == "127.0.0.1")
        val token = "a".repeat(64)
        ServerSocket().use { companion ->
            companion.reuseAddress = true
            companion.bind(InetSocketAddress(InetAddress.getByName(T09ProcessingConfig.HOST), T09ProcessingConfig.PORT))
            companion.soTimeout = 10_000
            val capture = FutureTask { captureRequest(companion, token) }
            // Only the fixture server listens here. The app still uses its normal T09 client.
            Thread(capture, "test-receipt-companion").apply { isDaemon = true }.start()
            withSelectedImage { pairing ->
                assertTrue(pairing.save(checkNotNull(T09ProcessingConfig.Pairing.parse(token))))
                onView(withId(R.id.preview_process_selected)).perform(sageScrollTo(), click())
                capture.get(15, TimeUnit.SECONDS)
                onView(withText("Receipt processing · HTTP 503")).check(matches(isDisplayed()))
                onView(withId(R.id.selected_processing_prepare_again)).check(doesNotExist())
            }
        }
    }

    private fun withSelectedImage(action: (CompanionPairingStore) -> Unit) {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val pairing = CompanionPairingStore(context)
        val source = File.createTempFile("receipt-preview-test-", ".png", context.cacheDir)
        val bitmap = Bitmap.createBitmap(57, 89, Bitmap.Config.ARGB_8888)
        try {
            bitmap.eraseColor(Color.RED)
            source.outputStream().use { assertTrue(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) }
            assertTrue(pairing.forget())
            Intents.init()
            try {
                val picker = if (Build.VERSION.SDK_INT >= 33) MediaStore.ACTION_PICK_IMAGES else Intent.ACTION_OPEN_DOCUMENT
                Intents.intending(hasAction(picker)).respondWith(ActivityResult(
                    Activity.RESULT_OK, Intent().setData(Uri.fromFile(source)),
                ))
                ActivityScenario.launch(MainActivity::class.java).use {
                    onView(withId(R.id.home_add_receipt)).perform(click())
                    onView(withId(R.id.add_import_image)).perform(scrollTo(), click())
                    onView(withId(R.id.preview_process_selected)).check(matches(withText(R.string.t09_processing_action)))
                    onView(withText(R.string.selected_processing_action)).check(doesNotExist())
                    action(pairing)
                }
            } finally {
                Intents.release()
                assertTrue(pairing.forget())
            }
        } finally {
            bitmap.recycle()
            source.delete()
        }
    }

    private fun captureRequest(companion: ServerSocket, token: String) {
        companion.accept().use { socket ->
            socket.soTimeout = 10_000
            val input = BufferedInputStream(socket.getInputStream())
            assertEquals("POST /v1/receipts/process HTTP/1.1", input.readHeaderLine())
            val headers = generateSequence { input.readHeaderLine().takeIf(String::isNotEmpty) }
                .associate { line -> line.substringBefore(':').lowercase(Locale.ROOT) to line.substringAfter(':').trim() }
            assertEquals("Bearer $token", headers["authorization"])
            assertEquals("image/png", headers["content-type"])
            assertTrue(headers.getValue("x-request-id").startsWith("selected-request-"))
            assertTrue(headers.getValue("x-image-id").startsWith("selected-image-"))
            val png = ByteArray(headers.getValue("content-length").toInt())
            DataInputStream(input).readFully(png)
            val image = checkNotNull(BitmapFactory.decodeByteArray(png, 0, png.size))
            try {
                assertEquals(57, image.width)
                assertEquals(89, image.height)
                assertEquals(Color.RED, image.getPixel(image.width / 2, image.height / 2))
            } finally {
                image.recycle()
            }
            socket.getOutputStream().write(
                "HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".toByteArray(),
            )
        }
        companion.soTimeout = 600
        val second = try { companion.accept() } catch (_: SocketTimeoutException) { null }
        second?.close()
        assertEquals("A single tap must not submit twice", null, second)
    }

    private fun BufferedInputStream.readHeaderLine(): String {
        val bytes = ByteArrayOutputStream()
        do {
            val byte = read()
            check(byte >= 0 && bytes.size() < 2048) { "Incomplete test request header" }
            if (byte == '\r'.code) break
            bytes.write(byte)
        } while (true)
        check(read() == '\n'.code) { "Invalid test request header line ending" }
        return bytes.toString(Charsets.US_ASCII.name())
    }
}
