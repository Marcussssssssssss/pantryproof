package com.pantryproof.prototype

import android.app.Activity
import android.graphics.Bitmap
import android.os.Bundle
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import com.pantryproof.prototype.ui.PantryActionStyle
import com.pantryproof.prototype.ui.PantryBannerTone
import com.pantryproof.prototype.ui.PantryUiComponents
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.HttpURLConnection
import java.net.Proxy
import java.net.URL
import java.util.concurrent.Executors

/** Variant-only probe. The request never receives an image URI, draft, endpoint or credential. */
internal class UsbFixtureActivity : Activity() {
    private val worker = Executors.newSingleThreadExecutor()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val ui = PantryUiComponents(this)
        val pad = ui.pageGutter()
        val result = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        lateinit var send: Button
        send = ui.actionButton(getString(R.string.usb_fixture_send), PantryActionStyle.PRIMARY) {
            sendFixture(send, result, ui)
        }
        setContentView(LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(ui.appBar(title.toString(), showBack = true) { finish() })
            addView(ScrollView(this@UsbFixtureActivity).apply {
                addView(LinearLayout(this@UsbFixtureActivity).apply {
                    orientation = LinearLayout.VERTICAL
                    setPadding(pad, pad, pad, pad)
                    addView(ui.banner(ENDPOINT, getString(R.string.usb_fixture_description), PantryBannerTone.INFO))
                    addView(send)
                    addView(result)
                })
            }, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
            ViewCompat.setOnApplyWindowInsetsListener(this) { view, insets ->
                view.setPadding(0, 0, 0, insets.getInsets(WindowInsetsCompat.Type.systemBars()).bottom)
                insets
            }
        })
    }

    private fun sendFixture(button: Button, result: LinearLayout, ui: PantryUiComponents) {
        button.isEnabled = false
        fun show(message: Int, tone: PantryBannerTone) {
            result.removeAllViews()
            result.addView(ui.banner(getString(message), "", tone))
        }
        show(R.string.usb_fixture_pending, PantryBannerTone.INFO)
        worker.execute {
            val message = try {
                if (exchangeFixture()) R.string.usb_fixture_pass else R.string.usb_fixture_unexpected
            } catch (_: IOException) {
                R.string.usb_fixture_unreachable
            }
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                show(message, if (message == R.string.usb_fixture_pass) PantryBannerTone.SUCCESS else PantryBannerTone.ERROR)
                button.isEnabled = true
            }
        }
    }

    private fun exchangeFixture(): Boolean {
        val bitmap = Bitmap.createBitmap(16, 16, Bitmap.Config.ARGB_8888)
        val png = try {
            bitmap.eraseColor(0xff426348.toInt())
            ByteArrayOutputStream().apply { bitmap.compress(Bitmap.CompressFormat.PNG, 100, this) }.toByteArray()
        } finally {
            bitmap.recycle()
        }
        val connection = URL(ENDPOINT).openConnection(Proxy.NO_PROXY) as HttpURLConnection
        try {
            connection.requestMethod = "POST"
            connection.doOutput = true
            connection.instanceFollowRedirects = false
            connection.useCaches = false
            connection.connectTimeout = TIMEOUT_MS
            connection.readTimeout = TIMEOUT_MS
            connection.setRequestProperty("Content-Type", "image/png")
            connection.setRequestProperty("Connection", "close")
            connection.setFixedLengthStreamingMode(png.size)
            connection.outputStream.use { it.write(png) }
            if (connection.responseCode != HttpURLConnection.HTTP_OK ||
                connection.contentLength != expectedReply.size
            ) return false
            return connection.inputStream.use { input -> expectedReply.all { input.read() == it.toInt() } }
        } finally {
            connection.disconnect()
        }
    }

    override fun onDestroy() {
        worker.shutdownNow()
        super.onDestroy()
    }

    private companion object {
        const val ENDPOINT = "http://127.0.0.1:8765/dev/pantryproof/usb-fixture-v1"
        const val TIMEOUT_MS = 3_000
        val expectedReply = "PANTRYPROOF_USB_FIXTURE_V1_OK\n".toByteArray(Charsets.US_ASCII)
    }
}
