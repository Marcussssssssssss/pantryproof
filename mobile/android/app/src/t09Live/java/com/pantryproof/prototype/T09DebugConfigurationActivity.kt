package com.pantryproof.prototype

import android.app.Activity
import android.app.AlertDialog
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.view.View
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import com.pantryproof.prototype.data.T09ProcessingConfig
import com.pantryproof.prototype.data.CompanionPairingStore
import com.pantryproof.prototype.data.T09ProcessingConfig.Connection
import com.pantryproof.prototype.data.T09ProcessingConfig.Pairing
import com.pantryproof.prototype.ui.PantryActionStyle
import com.pantryproof.prototype.ui.PantryBannerTone
import com.pantryproof.prototype.ui.PantryUiComponents

internal class T09DebugConfigurationActivity : Activity() {
    private lateinit var bearerInput: EditText
    private val store by lazy { CompanionPairingStore(this) }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!T09ProcessingConfig.isCapable(packageName)) {
            finish()
            return
        }
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        @Suppress("DEPRECATION")
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
        val ui = PantryUiComponents(this)
        val padding = ui.dimen(R.dimen.pantry_page_gutter)
        val pairing = store.read()
        bearerInput = EditText(this).apply {
            setSingleLine()
            setHint(R.string.t09_debug_bearer_hint)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD or
                InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            imeOptions = EditorInfo.IME_ACTION_DONE or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING or
                EditorInfo.IME_FLAG_NO_EXTRACT_UI
            setOnEditorActionListener { _, action, _ ->
                if (action == EditorInfo.IME_ACTION_DONE) {
                    applyConfiguration()
                    true
                } else false
            }
            isSaveEnabled = false
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                importantForContentCapture = View.IMPORTANT_FOR_CONTENT_CAPTURE_NO
            }
        }
        val form = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(padding, padding, padding, padding)
            val saved = when (pairing?.active) {
                Connection.USB -> getString(R.string.companion_using_usb)
                Connection.WIFI -> getString(R.string.companion_using_wifi, pairing.wifiHost)
                null -> getString(R.string.companion_unpaired)
            }
            addView(ui.banner(saved, getString(R.string.t09_debug_configuration_instructions), PantryBannerTone.INFO))
            if (pairing?.wifiHost != null) {
                val alternate = if (pairing.active == Connection.USB) Connection.WIFI else Connection.USB
                val label = getString(if (alternate == Connection.USB) R.string.companion_use_usb else R.string.companion_use_wifi)
                addView(ui.actionButton(label, PantryActionStyle.SECONDARY) {
                    if (store.save(pairing.use(alternate))) finish() else showStorageError()
                })
            }
            addView(bearerInput)
            addView(ui.actionButton(getString(R.string.t09_debug_configure), PantryActionStyle.PRIMARY) {
                applyConfiguration()
            })
            if (pairing != null) {
                addView(ui.actionButton(getString(R.string.companion_forget), PantryActionStyle.SECONDARY) {
                    AlertDialog.Builder(this@T09DebugConfigurationActivity)
                        .setMessage(R.string.companion_forget_confirmation)
                        .setNegativeButton(android.R.string.cancel, null)
                        .setPositiveButton(R.string.companion_forget) { _, _ ->
                            if (store.forget()) finish() else showStorageError()
                        }.show()
                })
            }
        }
        setContentView(LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(ui.appBar(title.toString(), showBack = true) { finish() })
            addView(ScrollView(this@T09DebugConfigurationActivity).apply { addView(form) })
            ViewCompat.setOnApplyWindowInsetsListener(this) { view, insets ->
                val bottom = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.ime()).bottom
                view.setPadding(0, 0, 0, bottom)
                insets
            }
        })
    }

    override fun onPause() {
        if (::bearerInput.isInitialized) bearerInput.text.clear()
        super.onPause()
    }

    private fun applyConfiguration() {
        val pairing = Pairing.parse(bearerInput.text.toString(), store.read())
        if (pairing == null) {
            bearerInput.error = getString(R.string.t09_debug_invalid_bearer)
        } else if (store.save(pairing)) {
            bearerInput.text.clear()
            finish()
        } else {
            showStorageError()
        }
    }

    private fun showStorageError() {
        AlertDialog.Builder(this).setMessage(R.string.companion_storage_error)
            .setPositiveButton(android.R.string.ok, null).show()
    }
}
