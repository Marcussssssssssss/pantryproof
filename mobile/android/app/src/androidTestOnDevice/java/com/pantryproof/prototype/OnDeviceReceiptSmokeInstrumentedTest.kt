package com.pantryproof.prototype

import android.Manifest
import android.app.Activity
import android.app.Instrumentation.ActivityResult
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.provider.MediaStore
import android.widget.EditText
import androidx.test.core.app.ActivityScenario
import androidx.test.espresso.Espresso.closeSoftKeyboard
import androidx.test.espresso.Espresso.onView
import androidx.test.espresso.action.ViewActions.click
import androidx.test.espresso.action.ViewActions.replaceText
import androidx.test.espresso.assertion.ViewAssertions.doesNotExist
import androidx.test.espresso.assertion.ViewAssertions.matches
import androidx.test.espresso.intent.Intents
import androidx.test.espresso.intent.matcher.IntentMatchers.hasAction
import androidx.test.espresso.matcher.RootMatchers.isDialog
import androidx.test.espresso.matcher.RootMatchers.isPlatformPopup
import androidx.test.espresso.matcher.ViewMatchers.hasDescendant
import androidx.test.espresso.matcher.ViewMatchers.isAssignableFrom
import androidx.test.espresso.matcher.ViewMatchers.isDisplayed
import androidx.test.espresso.matcher.ViewMatchers.withContentDescription
import androidx.test.espresso.matcher.ViewMatchers.withHint
import androidx.test.espresso.matcher.ViewMatchers.withId
import androidx.test.espresso.matcher.ViewMatchers.withParent
import androidx.test.espresso.matcher.ViewMatchers.withText
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.pantryproof.prototype.contract.review.ReviewReadiness
import com.pantryproof.prototype.data.InventoryCategory
import com.pantryproof.prototype.data.InventoryUnit
import com.pantryproof.prototype.data.ManualInventoryStore
import com.pantryproof.prototype.data.PurchaseRecord
import com.pantryproof.prototype.data.PurchaseSource
import com.pantryproof.prototype.data.ReceiptConfirmation
import com.pantryproof.prototype.data.ReceiptConfirmationMode
import com.pantryproof.prototype.data.ReceiptProcessingLifecycle
import com.pantryproof.prototype.ui.LiveReceiptReviewDraft
import com.pantryproof.prototype.ui.SelectedImageProcessingController
import java.io.File
import java.security.MessageDigest
import java.time.LocalDate
import java.util.Locale
import org.hamcrest.Matchers.allOf
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith

/** Only the system picker result is controlled. OCR and review use the app's bundled runtimes. */
@RunWith(AndroidJUnit4::class)
class OnDeviceReceiptSmokeInstrumentedTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val context = instrumentation.targetContext
    private data class FixtureRow(
        val description: String,
        val qty: String,
        val price: String,
        val total: String,
        val inventory: Boolean,
        val category: InventoryCategory = InventoryCategory.UNCATEGORIZED,
    )
    private val rows = listOf(
        FixtureRow("LIME WATER 1000ML", "1", "3.50", "3.50", true, InventoryCategory.DRY_FOOD),
        FixtureRow("WHITE BREAD", "2", "2.50", "5.00", true),
        FixtureRow("DISH SOAP", "1", "4.50", "4.50", false),
    )

    @Test
    @Suppress("DEPRECATION")
    fun generatedReceiptProducesLocalOcrAndFittedReview() {
        val permissions = context.packageManager.getPackageInfo(context.packageName, PackageManager.GET_PERMISSIONS)
            .requestedPermissions.orEmpty()
        assertFalse("The standalone APK must not request Internet access", Manifest.permission.INTERNET in permissions)

        val input = File.createTempFile("standalone-generated-receipt-", ".png", context.cacheDir)
        try {
            drawReceipt(input)
            val sourceSha = sha256(input.readBytes())
            Intents.init()
            try {
                val picker = if (Build.VERSION.SDK_INT >= 33) MediaStore.ACTION_PICK_IMAGES else Intent.ACTION_OPEN_DOCUMENT
                Intents.intending(hasAction(picker)).respondWith(ActivityResult(
                    Activity.RESULT_OK, Intent().setData(Uri.fromFile(input)),
                ))
                ActivityScenario.launch(MainActivity::class.java).use { scenario ->
                    onView(withId(R.id.sage_development_tools)).check(doesNotExist())
                    onView(withId(R.id.home_add_receipt)).perform(click())
                    onView(withId(R.id.add_import_image)).perform(sageScrollTo(), click())
                    onView(withId(R.id.preview_selected_image)).check(matches(isDisplayed()))
                    onView(withText(R.string.receipt_processing_setup)).check(doesNotExist())
                    val started = SystemClock.elapsedRealtime()
                    onView(withId(R.id.preview_process_selected)).perform(sageScrollTo(), click())
                    val draft = awaitReview(scenario)
                    val elapsed = SystemClock.elapsedRealtime() - started
                    onView(withText(R.string.live_review_title)).check(matches(isDisplayed()))

                    val review = requireNotNull(draft.wrapper?.review)
                    val ocr = requireNotNull(review.ocr)
                    val recognized = ocr.tokens.joinToString(" ") { it.text }.uppercase(Locale.ROOT)
                    assertTrue("Generated retailer text was not recognized: $recognized", "GT MART" in recognized)
                    assertTrue("Generated item text was not recognized: $recognized", "WHITE BREAD" in recognized)
                    assertTrue("OCR regions must carry OCR confidence and polygon coordinates",
                        ocr.tokens.isNotEmpty() && ocr.tokens.all { it.rawConfidence != null && it.polygon.size >= 4 })
                    assertTrue("Layout extraction produced no purchased rows", draft.items.isNotEmpty())
                    assertEquals(ReviewReadiness.POLICY_APPLIED, review.readiness)
                    assertTrue("The fitted pipeline did not score any review field", review.fields.any { it.probability != null })
                    instrumentation.sendStatus(2, Bundle().apply {
                        putString("pantryproof_input_sha256", sourceSha)
                        putString("pantryproof_review_sha256", sha256(requireNotNull(draft.wrapper).evidenceBytes()))
                        putInt("pantryproof_ocr_regions", ocr.tokens.size)
                        putInt("pantryproof_ocr_width", ocr.width)
                        putInt("pantryproof_ocr_height", ocr.height)
                        putInt("pantryproof_layout_rows", draft.items.size)
                        putInt("pantryproof_scored_fields", review.fields.count { it.probability != null })
                        putString("pantryproof_policy_readiness", review.readiness.name)
                        putString("pantryproof_receipt_disposition", review.disposition.name)
                        putLong("pantryproof_preview_to_review_ms", elapsed)
                    })

                    checkRowEditing(scenario, draft)
                    val plan = approveGeneratedValues(scenario, draft)
                    onView(withText("Choose confirmation mode")).perform(click())
                    onView(withText("Inventory and receipt")).inRoot(isDialog()).perform(click())
                    onView(withText("Confirm inventory and save receipt")).inRoot(isDialog()).check(matches(isDisplayed()))
                    onView(withText("Confirm")).inRoot(isDialog()).perform(click())
                    awaitHouseholdInventory(scenario)

                    val saved = verifyDurablePurchase(plan.identity, afterRestart = false)
                    assertEquals(plan.history, saved.copy(evidenceFile = null, originalFile = null))
                    val store = ManualInventoryStore(context)
                    val original = requireNotNull(store.originalFile(plan.identity)).readBytes()
                    val evidence = File(context.filesDir, requireNotNull(saved.evidenceFile)).readBytes()
                    val stock = store.load()
                    val history = store.history()
                    assertEquals(sourceSha, sha256(original))
                    assertEquals(plan.evidenceDigest, sha256(evidence))
                    assertEquals(ManualInventoryStore.Commit.REPLAYED, store.commit(plan, evidence, original))
                    val recategorized = plan.copy(stock = plan.stock.map { item ->
                        if (item.household.category == InventoryCategory.DRY_FOOD) {
                            item.copy(household = item.household.copy(category = InventoryCategory.DAIRY_EGGS))
                        } else item
                    })
                    assertEquals(ManualInventoryStore.Commit.CONFLICT, store.commit(recategorized, evidence, original))
                    assertEquals(stock, store.load())
                    assertEquals(history, store.history())
                }
            } finally {
                Intents.release()
            }
        } finally {
            check(!input.exists() || input.delete()) { "Generated test input cleanup failed" }
        }
    }

    @Test
    fun generatedPurchaseSurvivesColdRestart() {
        val identity = InstrumentationRegistry.getArguments().getString("receiptConfirmationId")
        assumeTrue("Pass the confirmation ID emitted by the first test after force-stopping the app",
            identity != null && Regex("[0-9a-f]{64}").matches(identity))
        ActivityScenario.launch(MainActivity::class.java).use {
            onView(withId(R.id.screen_inventory)).check(matches(isDisplayed()))
            verifyDurablePurchase(requireNotNull(identity), afterRestart = true)
            onView(withId(R.id.receipt_history)).perform(click())
            onView(withText("Receipt History")).check(matches(isDisplayed()))
        }
    }

    /** Simulate approval and corrections of the known fixture after recording real machine evidence. */
    private fun approveGeneratedValues(
        scenario: ActivityScenario<MainActivity>,
        draft: LiveReceiptReviewDraft,
    ): ReceiptConfirmation {
        lateinit var plan: ReceiptConfirmation
        scenario.onActivity {
            val today = LocalDate.now()
            assertTrue(draft.storeName.edit("GT MART SDN BHD", today))
            assertTrue(draft.purchaseDate.edit(minOf(today, LocalDate.of(2026, 12, 3)).toString(), today))
            assertTrue(draft.receiptTotal.edit("13.00", today))
            val unmatched = draft.items.toMutableList()
            var extracted = 0
            rows.forEach { row ->
                val key = row.description.split(' ').take(2).joinToString("")
                val found = unmatched.firstOrNull { candidate ->
                    candidate.description.displayed?.uppercase(Locale.ROOT)?.filter(Char::isLetterOrDigit)?.contains(key) == true
                }
                val item = if (found == null) {
                    val added = draft.addPurchasedItem(row.description, row.qty, row.price, row.total, today)
                    (added as LiveReceiptReviewDraft.AddedItem.Ready).item
                } else {
                    unmatched.remove(found)
                    extracted++
                    assertTrue(found.description.edit(row.description, today))
                    assertTrue(found.quantity.edit(row.qty, today))
                    assertTrue(found.unitPrice.edit(row.price, today))
                    assertTrue(found.lineTotal.edit(row.total, today))
                    found
                }
                item.selected = row.inventory
                item.inventoryUnit = if (row.inventory) InventoryUnit.EACH else InventoryUnit.UNKNOWN
                item.inventoryCategory = row.category
            }
            assertTrue("None of the saved rows matched extracted purchased items", extracted > 0)
            unmatched.forEach { assertTrue(draft.remove(it)) }
            draft.keepOriginal = true
            val includedItem = draft.items.first { it.selected }
            val approvedQuantity = requireNotNull(includedItem.quantity.displayed)
            includedItem.quantity.leaveUnresolved()
            assertTrue(draft.confirmation(ReceiptConfirmationMode.INVENTORY_AND_RECEIPT, today, acknowledged = false)
                is LiveReceiptReviewDraft.ConfirmationCheck.Blocked)
            assertTrue(draft.confirmation(ReceiptConfirmationMode.INVENTORY_ONLY, today, acknowledged = true)
                is LiveReceiptReviewDraft.ConfirmationCheck.Blocked)
            assertTrue(includedItem.quantity.edit(approvedQuantity, today))
            val checked = draft.confirmation(ReceiptConfirmationMode.INVENTORY_AND_RECEIPT, today, acknowledged = false)
            check(checked is LiveReceiptReviewDraft.ConfirmationCheck.Ready) { "Generated review cannot be confirmed: $checked" }
            plan = checked.confirmation
        }
        return plan
    }

    private fun verifyDurablePurchase(identity: String, afterRestart: Boolean): PurchaseRecord {
        val reopened = ManualInventoryStore(context)
        val purchase = requireNotNull(reopened.history()).single { it.confirmationId == identity }
        val inventory = requireNotNull(reopened.load()).filter { it.id.startsWith("${ManualInventoryStore.LIVE_ROW_PREFIX}$identity-") }
        assertEquals(PurchaseSource.SCANNED, purchase.source)
        assertEquals("13.00".toBigDecimal(), purchase.total)
        assertEquals(rows.size, purchase.rows.size)
        assertEquals(rows.associate { it.description to it.inventory }, purchase.rows.associate { it.description to it.included })
        assertEquals(rows.filter { it.inventory }.map { it.description }.toSet(), inventory.map { it.name }.toSet())
        assertEquals(2, inventory.size)
        inventory.forEach { saved ->
            val expected = rows.single { it.description == saved.name }
            assertEquals(0, expected.qty.toBigDecimal().compareTo(saved.quantity))
            assertEquals(InventoryUnit.EACH, saved.unit)
            assertEquals(expected.category, saved.household.category)
        }
        assertTrue(purchase.fieldAudit.any { it.source == "USER" })
        val original = requireNotNull(reopened.originalFile(identity))
        val review = File(context.filesDir, requireNotNull(purchase.evidenceFile))
        assertTrue(original.length() > 0 && review.length() > 0)
        instrumentation.sendStatus(2, Bundle().apply {
            putString("pantryproof_confirmation_id", identity)
            putBoolean("pantryproof_verified_after_restart", afterRestart)
            putInt("pantryproof_saved_inventory_rows", inventory.size)
            putInt("pantryproof_saved_receipt_rows", purchase.rows.size)
            putInt("pantryproof_saved_excluded_rows", purchase.rows.count { !it.included })
            putString("pantryproof_saved_original_sha256", sha256(original.readBytes()))
            putString("pantryproof_saved_review_sha256", sha256(review.readBytes()))
        })
        return purchase
    }

    private fun checkRowEditing(scenario: ActivityScenario<MainActivity>, draft: LiveReceiptReviewDraft) {
        val initialCount = draft.items.size
        onView(withId(R.id.live_review_add_purchased_item)).perform(sageScrollTo(), click())
        fillDialogField(R.string.field_description, "SMOKE ADDED ROW")
        fillDialogField(R.string.field_quantity, "1")
        fillDialogField(R.string.field_line_total, "1.00")
        onView(withText(R.string.live_review_include_inventory)).inRoot(isDialog()).perform(sageScrollTo(), click())
        onView(withId(R.id.inventory_category)).inRoot(isDialog()).perform(sageScrollTo(), click())
        onView(withText(R.string.category_dairy_eggs)).inRoot(isPlatformPopup()).perform(click())
        onView(withText("Add item")).inRoot(isDialog()).perform(click())
        scenario.onActivity {
            assertEquals(initialCount + 1, draft.items.size)
            val added = draft.items.last()
            assertEquals("SMOKE ADDED ROW", added.description.displayed)
            assertTrue(added.selected)
            assertEquals(InventoryCategory.DAIRY_EGGS, added.inventoryCategory)
        }
        onView(allOf(withText("Remove from receipt"),
            withParent(hasDescendant(withContentDescription("Include item ${initialCount + 1} in inventory")))))
            .perform(sageScrollTo(), click())
        scenario.onActivity {
            assertEquals(initialCount, draft.items.size)
            assertEquals("SMOKE ADDED ROW", draft.removed.single().description.displayed)
        }
    }

    private fun fillDialogField(hint: Int, value: String) {
        onView(allOf(isAssignableFrom(EditText::class.java), withHint(context.getString(hint))))
            .inRoot(isDialog()).perform(sageScrollTo(), replaceText(value))
        closeSoftKeyboard()
    }

    private fun awaitReview(scenario: ActivityScenario<MainActivity>): LiveReceiptReviewDraft {
        val reviewField = MainActivity::class.java.getDeclaredField("liveReviewDraft").apply { isAccessible = true }
        val controllerField = MainActivity::class.java.getDeclaredField("selectedProcessingController")
            .apply { isAccessible = true }
        val deadline = SystemClock.elapsedRealtime() + 130_000L
        var draft: LiveReceiptReviewDraft? = null
        var state: ReceiptProcessingLifecycle.State? = null
        do {
            scenario.onActivity { activity ->
                draft = reviewField.get(activity) as? LiveReceiptReviewDraft
                state = (controllerField.get(activity) as? SelectedImageProcessingController)?.state
            }
            draft?.let { return it }
            if (state is ReceiptProcessingLifecycle.State.Finished) break
            SystemClock.sleep(100)
        } while (SystemClock.elapsedRealtime() < deadline)
        error("The standalone receipt did not reach editable review. Processing state was $state")
    }

    private fun drawReceipt(file: File) {
        val bitmap = Bitmap.createBitmap(880, 570, Bitmap.Config.ARGB_8888)
        try {
            val canvas = Canvas(bitmap)
            canvas.drawColor(Color.WHITE)
            val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                color = Color.BLACK
                typeface = Typeface.MONOSPACE
                textSize = 34f
            }
            fun line(text: String, y: Float, x: Float = 55f) = canvas.drawText(text, x, y, paint)
            line("GT MART SDN BHD", 72f)
            line("TAX INVOICE", 124f)
            line("DATE: 03/12/2026", 176f)
            line("ITEM", 246f)
            line("QTY", 246f, 470f)
            line("UNIT", 246f, 570f)
            line("TOTAL", 246f, 715f)
            fun row(name: String, qty: String, unitPrice: String, lineTotal: String, y: Float) {
                line(name, y)
                line(qty, y, 470f)
                line(unitPrice, y, 570f)
                line(lineTotal, y, 715f)
            }
            rows.forEachIndexed { index, item -> row(item.description, item.qty, item.price, item.total, 306f + index * 60f) }
            line("NET TOTAL", 510f)
            line("13.00", 510f, 715f)
            file.outputStream().use { assertTrue(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) }
        } finally {
            bitmap.recycle()
        }
    }

    private fun sha256(data: ByteArray): String = MessageDigest.getInstance("SHA-256")
        .digest(data).joinToString("") { "%02x".format(it) }
}
