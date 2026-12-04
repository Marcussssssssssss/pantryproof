package com.pantryproof.prototype

import android.graphics.Bitmap
import android.os.SystemClock
import android.view.View
import androidx.test.core.app.ActivityScenario
import androidx.test.espresso.Espresso.onView
import androidx.test.espresso.action.ViewActions.click
import androidx.test.espresso.action.ViewActions.replaceText
import androidx.test.espresso.assertion.ViewAssertions.matches
import androidx.test.espresso.matcher.ViewMatchers.isDisplayed
import androidx.test.espresso.matcher.ViewMatchers.withId
import androidx.test.espresso.matcher.ViewMatchers.withTagValue
import androidx.test.espresso.matcher.ViewMatchers.withText
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.pantryproof.prototype.data.InventoryCategory
import com.pantryproof.prototype.data.InventoryProduct
import com.pantryproof.prototype.data.InventoryUnit
import com.pantryproof.prototype.data.ManualInventoryStore
import com.pantryproof.prototype.data.inventoryBatchProvenance
import com.pantryproof.prototype.ui.EditableReceipt
import com.pantryproof.prototype.ui.EditableReceiptItem
import com.pantryproof.prototype.ui.PantryUiState
import com.pantryproof.prototype.ui.PurchaseDateInput
import java.io.File
import java.time.LocalDate
import java.util.UUID
import org.hamcrest.CoreMatchers.equalTo
import org.hamcrest.CoreMatchers.not
import org.hamcrest.Matcher
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class InventoryAggregationInstrumentedTest {
    private val instrumentation get() = InstrumentationRegistry.getInstrumentation()
    private val context get() = instrumentation.targetContext
    private val store get() = ManualInventoryStore(context)
    private val restartFixture get() = File(context.filesDir, "v542-test-restart-fixture.txt")

    @Test fun legitimatePurchasesGroupAndBatchEditsKeepOriginalHistory() {
        val today = LocalDate.now()
        val first = receipt("QUAKER OAT SEGERA 1KG", today.minusDays(4), "8.00")
        val second = receipt("Quaker  oat segera 1kg", today.minusDays(1), "9.50")
        val state = PantryUiState(null, store)
        val ids = listOf(first, second).map { ManualInventoryStore.ROW_PREFIX + it.items.single().id }
        val receipts = listOf(first, second).map(state::manualReceiptIdentity)
        val expiryFirst = today.plusDays(12)
        val expirySecond = today.plusDays(5)
        val newExpiry = today.plusDays(20)
        var retainForRestart = false
        try {
            assertEquals(ManualInventoryStore.Commit.COMMITTED, state.commitManualReceipt(first, false, null))
            assertEquals(ManualInventoryStore.Commit.REPLAYED, state.commitManualReceipt(first, false, null))
            assertEquals(ManualInventoryStore.Commit.COMMITTED, state.commitManualReceipt(second, false, null))
            state.refreshDurableInventory()
            for ((id, expiry) in ids.zip(listOf(expiryFirst, expirySecond))) {
                assertTrue(state.editInventoryBatchExpiry(state.inventory.single { it.id == id }, expiry))
            }
            val history = requireNotNull(store.history())
            val savedPurchases = history.filter { it.confirmationId in receipts }
            assertEquals(listOf("8.00", "9.50"), savedPurchases.map { it.rows.single().unitPrice?.toPlainString() })
            val product = group(ids)
            assertEquals("2 each", product.quantityLabel)
            assertEquals(expirySecond, product.earliestExpiry)

            ActivityScenario.launch(MainActivity::class.java).use {
                showProduct(product.id)
                assertProductTotal(product.id)
                screenshot("01-combined-inventory")
                tap(withTagValue(equalTo(product.id)))
                onView(withId(R.id.v542_product_details)).check(matches(isDisplayed()))
                onView(withId(R.id.v542_product_quantity)).check(matches(withText("2 each")))
                onView(withId(R.id.v542_stock_batches)).check(matches(not(isDisplayed())))
                screenshot("02-grouped-product")
                tap(withId(R.id.v542_stock_batches_toggle))
                onView(withId(R.id.v542_stock_batches)).check(matches(isDisplayed()))
                screenshot("03-expanded-stock-batches")

                tap(withTagValue(equalTo("inventory-decrease:" + product.id)))
                assertEquals(listOf("1", "0"), batchAmounts(ids))
                assertEquals(expiryFirst, group(ids).earliestExpiry)
                tap(withTagValue(equalTo("inventory-increase:" + product.id)))
                assertEquals(listOf("1", "1"), batchAmounts(ids))
                tap(withTagValue(equalTo("inventory-batch-edit:" + ids[1])))
                onView(withId(R.id.v542_batch_expiry_input)).perform(sageScrollTo(), replaceText(PurchaseDateInput.display(newExpiry)))
                tap(withId(R.id.v542_batch_expiry_save))
                assertEquals(listOf(expiryFirst, newExpiry), batches(ids).map { it.household.expiryDate })
                assertEquals(history, store.history())
                assertEquals("1", inventoryBatchProvenance(savedPurchases).getValue(ids[1]).purchasedQuantity.toPlainString())
            }
            ActivityScenario.launch(MainActivity::class.java).use {
                showProduct(product.id)
                assertProductTotal(product.id)
            }
            assertEquals(history, store.history())
            assertEquals(ManualInventoryStore.Commit.REPLAYED, state.commitManualReceipt(first, false, null))
            assertEquals(listOf("1", "1"), batchAmounts(ids))
            if (context.packageName.endsWith(".ondevice") &&
                InstrumentationRegistry.getArguments().getString("v542ColdRestart") == "true"
            ) {
                restartFixture.writeText((ids + receipts + listOf(expiryFirst.toString(), newExpiry.toString())).joinToString("\n"))
                retainForRestart = true
            }
        } finally {
            if (!retainForRestart) clean(ids, receipts)
        }
    }

    @Test fun groupedStockSurvivesColdRestart() {
        assumeTrue(restartFixture.isFile)
        val fixture = restartFixture.readLines()
        val ids = fixture.take(2)
        val receipts = fixture.subList(2, 4)
        try {
            val product = group(ids)
            assertEquals("2 each", product.quantityLabel)
            assertEquals(fixture.drop(4).map(LocalDate::parse), batches(ids).map { it.household.expiryDate })
            assertEquals(listOf("8.00", "9.50"), store.history()!!.filter { it.confirmationId in receipts }
                .map { it.rows.single().unitPrice?.toPlainString() })
            ActivityScenario.launch(MainActivity::class.java).use {
                showProduct(product.id)
                assertProductTotal(product.id)
            }
        } finally {
            clean(ids, receipts)
            assertTrue(restartFixture.delete())
        }
    }

    private fun receipt(description: String, date: LocalDate, price: String) = EditableReceipt(
        "V5.4.2 test market", date.toString(), mutableListOf(
            EditableReceiptItem(UUID.randomUUID().toString(), description, "1", price, price,
                InventoryCategory.DRY_FOOD, InventoryUnit.EACH),
        ), price, UUID.randomUUID().toString(),
    )

    private fun batches(ids: List<String>) = requireNotNull(store.load()).filter { it.id in ids }
    private fun batchAmounts(ids: List<String>) = batches(ids).map { it.quantity.toPlainString() }
    private fun group(ids: List<String>) = InventoryProduct.group(batches(ids)).single()
    private fun tap(matcher: Matcher<View>) = onView(matcher).perform(sageScrollTo(), click())

    private fun showProduct(id: String) {
        val row = onView(withTagValue(equalTo(id)))
        var displayed = false
        row.check { view, failure ->
            if (failure != null) throw failure
            displayed = requireNotNull(view).isShown
        }
        if (!displayed) tap(withText(R.string.category_dry_food))
        row.perform(sageScrollTo()).check(matches(isDisplayed()))
    }

    private fun assertProductTotal(id: String) = onView(withTagValue(equalTo(id)))
        .check(matches(androidx.test.espresso.matcher.ViewMatchers.hasDescendant(withText("2 each"))))

    private fun screenshot(name: String) {
        if (InstrumentationRegistry.getArguments().getString("v542Screenshots") != "true") return
        instrumentation.waitForIdleSync()
        SystemClock.sleep(250)
        val directory = File(context.filesDir, "v542-screenshots").apply { mkdirs() }
        val bitmap = requireNotNull(instrumentation.uiAutomation.takeScreenshot())
        try {
            File(directory, "$name.png").outputStream().use { assertTrue(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) }
        } finally { bitmap.recycle() }
    }

    private fun clean(ids: List<String>, receipts: List<String>) {
        assertNotNull(store.update { rows -> rows.filterNot { it.id in ids } })
        for (receipt in receipts) store.deleteHistory(receipt)
    }
}
