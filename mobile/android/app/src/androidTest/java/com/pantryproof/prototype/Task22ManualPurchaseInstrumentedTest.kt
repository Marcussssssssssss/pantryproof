package com.pantryproof.prototype

import android.content.ClipData
import android.content.ClipboardManager
import android.graphics.Bitmap
import android.os.SystemClock
import android.text.InputType
import android.widget.EditText
import androidx.test.core.app.ActivityScenario
import androidx.test.espresso.Espresso.onData
import androidx.test.espresso.Espresso.onView
import androidx.test.espresso.Espresso.pressBack
import androidx.test.espresso.action.ViewActions.click
import androidx.test.espresso.action.ViewActions.closeSoftKeyboard
import androidx.test.espresso.action.ViewActions.replaceText
import androidx.test.espresso.assertion.ViewAssertions.matches
import androidx.test.espresso.matcher.RootMatchers.isDialog
import androidx.test.espresso.matcher.ViewMatchers.hasErrorText
import androidx.test.espresso.matcher.ViewMatchers.isDisplayed
import androidx.test.espresso.matcher.ViewMatchers.withId
import androidx.test.espresso.matcher.ViewMatchers.withTagValue
import androidx.test.espresso.matcher.ViewMatchers.withText
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.pantryproof.prototype.data.InventoryCategory
import com.pantryproof.prototype.data.InventoryUnit
import com.pantryproof.prototype.data.ManualInventoryStore
import com.pantryproof.prototype.data.PurchaseSource
import com.pantryproof.prototype.ui.PurchaseDateInput
import com.pantryproof.prototype.ui.ReceiptValidator
import org.hamcrest.Matchers.containsString
import org.hamcrest.Matchers.equalTo
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import java.time.LocalDate

@RunWith(AndroidJUnit4::class)
class Task22ManualPurchaseInstrumentedTest {
    private val instrument = InstrumentationRegistry.getInstrumentation()
    private val context get() = instrument.targetContext
    private val store get() = ManualInventoryStore(context)
    private val market = "Fixture Task 22 market"
    private val product = "Fixture fresh chicken"
    private val amount = R.id.review_item_0_quantity
    private val category = "Meat & Seafood"

    @After fun removeFixtures() {
        store.history().orEmpty().filter { it.store == market }.forEach { store.deleteHistory(it.confirmationId) }
        assertNotNull(store.update { it.filterNot { row -> row.name == product } })
    }

    @Test fun manualFractionPersistsAcrossReviewReloadAndStockConsumption() {
        lateinit var stockId: String
        ActivityScenario.launch(MainActivity::class.java).use { scene ->
            awaitHouseholdInventory(scene)
            openManual()
            field(R.id.review_store_name, market)
            field(R.id.review_purchase_date, "10-01-2025")
            field(R.id.review_item_0_description, product)
            chooseUnit("Not specified", "kg")
            assertDecimalKeyboard(scene, true)
            field(amount, "0.750")
            chooseUnit("kg", "each")
            assertDecimalKeyboard(scene, false)
            onView(withId(amount)).check(matches(withText("0.750")))
            onView(withId(amount)).check(matches(hasErrorText(ReceiptValidator.manualQuantityError(InventoryUnit.EACH))))
            screenshot("01-invalid-count-unit")
            chooseUnit("each", "L")
            field(amount, "1.250")
            assertDecimalKeyboard(scene, true)
            scene.onActivity { assertNull(it.findViewById<EditText>(amount).error) }
            chooseUnit("L", "kg")
            field(amount, "0.750")
            onView(withId(R.id.inventory_category)).perform(sageScrollTo(), click())
            onData(equalTo(category)).inAdapterView(withId(R.id.inventory_category_choices)).perform(click())
            field(R.id.review_item_0_unit_price, "20")
            field(R.id.review_item_0_line_total, "15")
            field(R.id.review_receipt_total, "15")
            scene.recreate()
            assertDecimalKeyboard(scene, true)
            onView(withText("Purchase unit: kg")).perform(sageScrollTo()).check(matches(isDisplayed()))
            onView(withId(amount)).check(matches(withText("0.750")))
            screenshot("02-entered-fractional-kg")
            onView(withId(R.id.manual_review_action)).perform(click())
            scene.recreate()
            onView(withText(containsString("Qty: 0.750 kg"))).perform(sageScrollTo()).check(matches(isDisplayed()))
            onView(withText(containsString("RM 20.00 per kg"))).check(matches(isDisplayed()))
            screenshot("03-exact-manual-review")
            onView(withId(R.id.manual_confirm)).check(matches(withText(R.string.v51_confirm_receipt))).perform(click())
            awaitHouseholdInventory(scene)
            onView(withText(R.string.sage_receipt_confirmed)).check(matches(isDisplayed()))
            screenshot("04-confirmation-success")
            onView(withId(R.id.inventory_success_dismiss)).perform(click())
            val stock = store.load()!!.single { it.name == product }
            stockId = stock.id
            assertEquals("0.750 kg", stock.quantityLabel)
            val history = store.history()!!.single { it.store == market }
            assertEquals("15.00", history.total.toPlainString())
            assertEquals(PurchaseSource.MANUAL, history.source)
            assertEquals("0.750", history.rows.single().quantity.toPlainString())
            assertEquals(InventoryUnit.KILOGRAM, history.rows.single().inventoryUnit)
            assertEquals("20.00", history.rows.single().unitPrice?.toPlainString())
            assertEquals("15.00", history.rows.single().lineTotal.toPlainString())
        }
        ActivityScenario.launch(MainActivity::class.java).use { scene ->
            awaitHouseholdInventory(scene)
            onView(withText(category)).perform(sageScrollTo(), click())
            onView(withText("0.750 kg")).perform(sageScrollTo()).check(matches(isDisplayed()))
            screenshot("05-reloaded-inventory")
            showHistoryItem()
            screenshot("06-history-before-consumption")
            onView(withId(R.id.app_bar_back)).perform(click(), click())
            openSageInventoryDetails(stockId)
            onView(withTagValue(equalTo("inventory-decrease:$stockId"))).perform(sageScrollTo(), click())
            onView(withText("0.749 kg")).perform(sageScrollTo()).check(matches(isDisplayed()))
            screenshot("07-after-stock-adjustment")
            onView(withTagValue(equalTo("inventory-edit:$stockId"))).perform(sageScrollTo(), click())
            field(R.id.inventory_minimum, "0.750")
            val expiry = LocalDate.now().plusDays(2)
            field(R.id.inventory_expiry, PurchaseDateInput.display(expiry))
            onView(withId(android.R.id.button1)).perform(click())
            assertEquals(expiry, store.load()!!.single { it.id == stockId }.household.expiryDate)
            assertEquals("0.750", store.load()!!.single { it.id == stockId }.household.minimumStock?.toPlainString())
            onView(withText("Low stock")).perform(sageScrollTo()).check(matches(isDisplayed()))
            showHistoryItem()
            screenshot("08-history-after-stock-adjustment")
            onView(withText("Delete receipt")).perform(sageScrollTo(), click())
            onView(withText("Delete receipt")).inRoot(isDialog()).perform(click())
            assertEquals("0.749 kg", store.load()!!.single { it.id == stockId }.quantityLabel)
            assertTrue(store.history()!!.none { it.store == market })
        }
    }

    @Test fun malformedPasteAndCancelledFractionalDraftLeaveNoPurchase() {
        ActivityScenario.launch(MainActivity::class.java).use { scene ->
            awaitHouseholdInventory(scene)
            openManual()
            field(R.id.review_store_name, market)
            field(R.id.review_purchase_date, "10-01-2025")
            field(R.id.review_item_0_description, product)
            chooseUnit("Not specified", "L")
            field(amount, "1.250")
            assertDecimalKeyboard(scene, true)
            field(R.id.review_item_0_line_total, "9")
            field(R.id.review_receipt_total, "9")
            onView(withId(amount)).perform(sageScrollTo())
            scene.onActivity { activity ->
                val clipboard = activity.getSystemService(ClipboardManager::class.java)
                val quantity = activity.findViewById<EditText>(amount)
                quantity.requestFocus()
                quantity.selectAll()
                clipboard.setPrimaryClip(ClipData.newPlainText("Disposable quantity fixture", "-1.250"))
                assertTrue(quantity.onTextContextMenuItem(android.R.id.paste))
                assertEquals("-1.250", quantity.text.toString())
                clipboard.setPrimaryClip(ClipData.newPlainText("", ""))
            }
            onView(withId(R.id.manual_review_action)).perform(closeSoftKeyboard(), click())
            onView(withId(amount)).check(matches(hasErrorText(ReceiptValidator.manualQuantityError(InventoryUnit.LITRE))))
            field(amount, "1.250")
            onView(withId(R.id.manual_add_item)).perform(sageScrollTo(), click())
            field(R.id.review_item_1_description, "Fixture extra line")
            chooseUnit("Not specified", "each")
            field(R.id.review_item_1_quantity, "2")
            field(R.id.review_item_1_line_total, "3")
            field(R.id.review_receipt_total, "12")
            onView(withId(R.id.manual_review_action)).perform(click())
            onView(withText(containsString("Qty: 1.250 L"))).perform(sageScrollTo()).check(matches(isDisplayed()))
            onView(withText(containsString("Qty: 2 each"))).perform(sageScrollTo()).check(matches(isDisplayed()))
            onView(withText(containsString("Qty: 1.250 L\n" + context.getString(R.string.v4_unit_price_optional))))
                .perform(sageScrollTo()).check(matches(isDisplayed()))
            onView(withId(R.id.app_bar_back)).perform(click())
            onView(withId(R.id.app_bar_back)).perform(click())
            onView(withText(R.string.review_discard_confirm)).inRoot(isDialog()).perform(click())
            awaitHouseholdInventory(scene)
            assertTrue(store.history()!!.none { it.store == market })
            assertTrue(store.load()!!.none { it.name == product || it.name == "Fixture extra line" })
        }
    }

    private fun openManual() {
        onView(withId(R.id.home_add_receipt)).perform(click())
        onView(withId(R.id.manual_without_image)).perform(sageScrollTo(), click())
    }

    private fun chooseUnit(from: String, to: String) {
        onView(withText("Purchase unit: $from")).perform(sageScrollTo(), click())
        onView(withText(to)).perform(click())
    }

    private fun assertDecimalKeyboard(scene: ActivityScenario<MainActivity>, decimal: Boolean) {
        scene.onActivity {
            val type = it.findViewById<EditText>(amount).inputType
            assertEquals(InputType.TYPE_CLASS_NUMBER, type and InputType.TYPE_MASK_CLASS)
            assertEquals(decimal, type and InputType.TYPE_NUMBER_FLAG_DECIMAL != 0)
        }
    }

    private fun showHistoryItem() {
        onView(withId(R.id.receipt_history)).perform(click())
        onView(withText("1 receipt \u00b7 RM 15.00 recorded spending")).perform(sageScrollTo()).check(matches(isDisplayed()))
        onView(withText(market)).perform(sageScrollTo(), click())
        onView(withText("Purchased quantity \u00b7 0.750 kg")).perform(sageScrollTo()).check(matches(isDisplayed()))
    }

    private fun field(id: Int, text: String) {
        onView(withId(id)).perform(sageScrollTo(), replaceText(text), closeSoftKeyboard())
    }

    private fun screenshot(name: String) {
        if (InstrumentationRegistry.getArguments().getString("task22Screenshots") != "true") return
        instrument.waitForIdleSync()
        SystemClock.sleep(350)
        val bitmap = checkNotNull(instrument.uiAutomation.takeScreenshot())
        try {
            File(context.filesDir, "task22-$name.png").outputStream().use {
                assertTrue(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it))
            }
        } finally {
            bitmap.recycle()
        }
    }
}
