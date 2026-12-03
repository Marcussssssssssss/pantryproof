package com.pantryproof.prototype

import android.Manifest
import android.app.Activity
import android.app.Instrumentation.ActivityResult
import android.content.Intent
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.net.Uri
import android.os.Build
import android.provider.MediaStore
import android.security.NetworkSecurityPolicy
import android.widget.EditText
import androidx.test.core.app.ActivityScenario
import androidx.test.espresso.Espresso.onView
import androidx.test.espresso.Espresso.pressBack
import androidx.test.espresso.action.ViewActions.click
import androidx.test.espresso.action.ViewActions.replaceText
import androidx.test.espresso.assertion.ViewAssertions.doesNotExist
import androidx.test.espresso.assertion.ViewAssertions.matches
import androidx.test.espresso.intent.Intents
import androidx.test.espresso.intent.matcher.IntentMatchers.hasAction
import androidx.test.espresso.matcher.ViewMatchers.isDisplayed
import androidx.test.espresso.matcher.ViewMatchers.withId
import androidx.test.espresso.matcher.ViewMatchers.withTagValue
import androidx.test.espresso.matcher.ViewMatchers.withText
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.pantryproof.prototype.data.InventoryCategory
import com.pantryproof.prototype.data.InventoryItem
import com.pantryproof.prototype.data.InventoryMetadata
import com.pantryproof.prototype.data.InventoryUnit
import com.pantryproof.prototype.data.ManualInventoryStore
import com.pantryproof.prototype.data.MockReceiptPresentationSource
import com.pantryproof.prototype.ui.EditableReceipt
import com.pantryproof.prototype.ui.EditableReceiptItem
import com.pantryproof.prototype.ui.PantryUiState
import java.io.ByteArrayOutputStream
import java.io.File
import java.time.LocalDate
import org.hamcrest.Matchers.equalTo
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class ProductionReadinessInstrumentedTest {
    private val app = InstrumentationRegistry.getInstrumentation().targetContext
    private val store = ManualInventoryStore(app)
    private val upgradeStore = "Task24C upgrade market"
    private val upgradeItem = "Task24C upgrade flour"
    private val stockId = "manual-inventory-task24c-stock"
    private val original get() = ByteArrayOutputStream().use { stream ->
        val bitmap = Bitmap.createBitmap(48, 64, Bitmap.Config.ARGB_8888)
        try { assertTrue(bitmap.compress(Bitmap.CompressFormat.PNG, 100, stream)) } finally { bitmap.recycle() }
        stream.toByteArray()
    }

    @Test fun freshReleaseUsesManualWorkflowsAndProductionPrivacy() {
        assertProductionPackage()
        assertEquals(emptyList<InventoryItem>(), store.load())
        assertTrue(store.history()!!.isEmpty())
        val image = File.createTempFile("task24c-receipt-", ".png", app.cacheDir)
        image.writeBytes(original)
        Intents.init()
        try {
            val picker = if (Build.VERSION.SDK_INT >= 33) MediaStore.ACTION_PICK_IMAGES else Intent.ACTION_OPEN_DOCUMENT
            Intents.intending(hasAction(picker)).respondWith(ActivityResult(Activity.RESULT_OK, Intent().setData(Uri.fromFile(image))))
            ActivityScenario.launch(MainActivity::class.java).use { scene ->
                onView(withId(R.id.inventory_summary)).check(matches(withText("0 items")))
                onView(withText(R.string.inventory_empty_title)).check(matches(isDisplayed()))
                onView(withId(R.id.sage_development_tools)).check(doesNotExist())
                recordSageScreen("24c-release-empty")
                onView(withId(R.id.inventory_filter)).perform(click())
                onView(withText("Demo")).check(doesNotExist())
                onView(withText("Receipt preview")).check(doesNotExist())
                onView(withText("All")).perform(click())

                onView(withId(R.id.inventory_add_item)).perform(click())
                onView(withId(R.id.inventory_item_name)).perform(replaceText("Task24C direct oats"))
                onView(withId(R.id.inventory_item_quantity)).perform(replaceText("2"))
                onView(withId(android.R.id.button1)).perform(click())
                val direct = store.load()!!.single { it.name == "Task24C direct oats" }
                openSageInventoryDetails(direct.id)
                onView(withTagValue(equalTo("inventory-increase:${direct.id}")))
                    .perform(sageScrollTo(), click())
                assertEquals(3.toBigDecimal(), store.load()!!.single().quantity)
                pressBack()

                onView(withId(R.id.home_add_receipt)).perform(click())
                onView(withId(R.id.add_use_demo)).check(doesNotExist())
                onView(withId(R.id.add_capture_image)).check(matches(isDisplayed()))
                onView(withId(R.id.manual_without_image)).check(matches(isDisplayed()))
                onView(withText(R.string.receipt_privacy_body)).check(doesNotExist())
                onView(withId(R.id.add_receipt_privacy)).perform(click())
                onView(withText(R.string.receipt_privacy_title)).check(matches(isDisplayed()))
                onView(withText(R.string.receipt_privacy_body)).check(matches(isDisplayed()))
                recordSageScreen("24c-release-receipt-privacy")
                onView(withId(android.R.id.button1)).perform(click())
                onView(withId(R.id.add_import_image)).perform(sageScrollTo(), click())
                onView(withId(R.id.preview_selected_image)).check(matches(isDisplayed()))
                onView(withId(R.id.preview_process_selected)).check(doesNotExist())
                onView(withText(R.string.receipt_processing_unavailable)).perform(sageScrollTo()).check(matches(isDisplayed()))
                onView(withId(R.id.keep_receipt_original)).check(matches(isDisplayed()))
                recordSageScreen("24c-release-preview-manual-fallback")
                onView(withId(R.id.preview_continue)).perform(click())
                scene.onActivity { activity ->
                    mapOf(
                        R.id.review_store_name to "Task24C offline market",
                        R.id.review_purchase_date to "10-01-2025",
                        R.id.review_item_0_description to "Task24C purchased rice",
                        R.id.review_item_0_quantity to "2",
                        R.id.review_item_0_line_total to "8.00",
                        R.id.review_receipt_total to "8.00",
                    ).forEach { (id, value) -> activity.findViewById<EditText>(id).setText(value) }
                }
                onView(withId(R.id.manual_review_action)).perform(sageScrollTo(), click())
                onView(withId(R.id.manual_confirm)).perform(click())
                awaitHouseholdInventory(scene)
                assertEquals(2, store.load()!!.size)
                val record = store.history()!!.single()
                assertEquals("Task24C offline market", record.store)
                assertNull(store.originalFile(record.confirmationId))
                onView(withId(R.id.receipt_history)).perform(click())
                onView(withText(record.store)).perform(sageScrollTo()).check(matches(isDisplayed()))
            }
        } finally {
            Intents.release()
            assertTrue(image.delete())
        }
    }

    @Test fun seedExistingReleaseForUpgrade() {
        assertEquals(emptyList<InventoryItem>(), store.load())
        assertTrue(store.history()!!.isEmpty())
        val stock = InventoryItem(stockId, "Jasmine Rice 5kg", "2.000".toBigDecimal(),
            ManualInventoryStore.STANDALONE_ROW_STATE, InventoryUnit.KILOGRAM,
            InventoryMetadata(InventoryCategory.DRY_FOOD, LocalDate.of(2030, 1, 3), "2.250".toBigDecimal()))
        assertNotNull(store.update { it + stock })
        val draft = EditableReceipt(upgradeStore, "2025-01-10",
            mutableListOf(EditableReceiptItem("task24c-purchase", upgradeItem, "0.750", "20.00", "15.00",
                unit = InventoryUnit.KILOGRAM)), "15.00", "task24c-confirmation")
        assertEquals(ManualInventoryStore.Commit.COMMITTED, PantryUiState(MockReceiptPresentationSource(), store)
            .commitManualReceipt(draft, arithmeticAcknowledged = false, original = original))
        val saved = store.history()!!.single()
        assertTrue(store.acknowledge(setOf(saved.confirmationId)))
        ActivityScenario.launch(MainActivity::class.java).use {
            onView(withId(R.id.inventory_summary)).check(matches(withText("5 items")))
        }
    }

    @Test fun upgradedReleaseRetainsStockHistoryAndOriginal() {
        assertProductionPackage()
        val rows = store.load()!!
        assertEquals(2, rows.size)
        val restored = PantryUiState(null, store)
        val demo = MockReceiptPresentationSource()
        restored.restore(demo.syntheticReceipt(), demo.syntheticInventory(), restoredDemoConfirmed = true)
        assertEquals(rows, restored.inventory)
        assertNull(restored.receipt)
        assertFalse(restored.confirmForInventoryPreview())
        val stock = rows.single { it.id == stockId }
        assertEquals("Jasmine Rice 5kg", stock.name)
        assertEquals("2.000", stock.quantity.toPlainString())
        assertEquals("2.250", stock.household.minimumStock?.toPlainString())
        assertEquals(LocalDate.of(2030, 1, 3), stock.household.expiryDate)
        assertEquals(InventoryCategory.DRY_FOOD, stock.household.category)
        assertEquals("0.750", rows.single { it.name == upgradeItem }.quantity.toPlainString())
        val record = store.history()!!.single()
        assertEquals(upgradeStore, record.store)
        assertEquals("0.750", record.rows.single().quantity.toPlainString())
        assertEquals("15.00", record.total.toPlainString())
        assertArrayEquals(original, store.originalFile(record.confirmationId)!!.readBytes())
        ActivityScenario.launch(MainActivity::class.java).use { scene ->
            onView(withId(R.id.inventory_summary)).check(matches(withText("2 items")))
            onView(withId(R.id.sage_development_tools)).check(doesNotExist())
            scene.recreate()
            onView(withId(R.id.inventory_summary)).check(matches(withText("2 items")))
            onView(withId(R.id.receipt_history)).perform(click())
            onView(withText(upgradeStore)).perform(sageScrollTo()).check(matches(isDisplayed()))
        }
    }

    private fun assertProductionPackage() {
        assertEquals("com.pantryproof.prototype", app.packageName)
        assertEquals(0, app.applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE)
        val permissions = app.packageManager.getPackageInfo(app.packageName, PackageManager.GET_PERMISSIONS)
            .requestedPermissions.orEmpty().toSet()
        assertFalse(permissions.any { it == Manifest.permission.INTERNET || it == Manifest.permission.CAMERA ||
            it.startsWith("android.permission.READ_MEDIA") || it == Manifest.permission.READ_EXTERNAL_STORAGE })
        assertFalse(NetworkSecurityPolicy.getInstance().isCleartextTrafficPermitted("10.0.2.2"))
    }
}
