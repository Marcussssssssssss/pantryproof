package com.pantryproof.prototype

import android.graphics.Bitmap
import android.graphics.Rect
import android.graphics.drawable.LayerDrawable
import android.os.ParcelFileDescriptor.AutoCloseInputStream
import android.os.SystemClock
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import android.widget.TextView
import androidx.test.core.app.ActivityScenario
import androidx.test.espresso.Espresso.onView
import androidx.test.espresso.action.ViewActions.click
import androidx.test.espresso.action.ViewActions.closeSoftKeyboard
import androidx.test.espresso.action.ViewActions.replaceText
import androidx.test.espresso.assertion.ViewAssertions.doesNotExist
import androidx.test.espresso.assertion.ViewAssertions.matches
import androidx.test.espresso.matcher.RootMatchers.isPlatformPopup
import androidx.test.espresso.matcher.ViewMatchers.*
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.pantryproof.prototype.data.InventoryUnit
import com.pantryproof.prototype.data.ManualInventoryStore
import org.hamcrest.Matcher
import org.hamcrest.Matchers.allOf
import org.hamcrest.Matchers.equalTo
import org.hamcrest.Matchers.not
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class SageV535FormsInstrumentedTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val context get() = instrumentation.targetContext
    private val quantity = withId(R.id.inventory_item_quantity)
    private val minimum = withId(R.id.inventory_minimum)
    private val info = withId(R.id.inventory_minimum_info)
    private val save = withId(android.R.id.button1)
    private val decrease = withContentDescription(context.getString(R.string.inventory_decrease,
        context.getString(R.string.inventory_item_quantity)))
    private val increase = withContentDescription(context.getString(R.string.inventory_increase,
        context.getString(R.string.inventory_item_quantity)))

    @Test fun addAndEditUseAnEditableStepperAndSaveMinimumStock() {
        val name = "Fixture V535 rice"
        val store = ManualInventoryStore(context)
        try {
            ActivityScenario.launch(MainActivity::class.java).use {
                openAdd()
                onView(quantity).check(matches(withText("")))
                onView(withText("Tap number to edit")).check(doesNotExist())
                onView(decrease).check(matches(not(isEnabled())))
                onView(increase).perform(sageScrollTo(), click())
                assertStepper("1", focused = false)
                onView(decrease).perform(click())
                onView(quantity).check(matches(withText("0")))
                onView(decrease).check(matches(not(isEnabled())))
                chooseUnit("Inventory unit: Not specified")
                onView(withId(R.id.inventory_item_name)).perform(replaceText(name))
                onView(quantity).perform(sageScrollTo(), click())
                assertStepper("0", focused = true)
                onView(quantity).perform(replaceText("999999.999"), closeSoftKeyboard())
                assertStepper("999999.999", focused = true)
                onView(increase).check(matches(not(isEnabled())))
                onView(quantity).perform(replaceText("0.750"), closeSoftKeyboard())
                onView(decrease).perform(click())
                onView(quantity).check(matches(withText("0.749")))
                onView(increase).perform(click())
                onView(quantity).check(matches(withText("0.750")))
                onView(minimum).perform(sageScrollTo(), click(), replaceText("1.000"), closeSoftKeyboard())
                onView(quantity).perform(sageScrollTo())
                screenshot("01-add-item")
                onView(withText(R.string.inventory_minimum_help)).check(doesNotExist())
                onView(minimum).perform(sageScrollTo(), click())
                onView(minimum).check { view, missing ->
                    if (missing != null) throw missing
                    assertTrue(view.hasFocus())
                    view.context.getSystemService(InputMethodManager::class.java)
                        .showSoftInput(view, InputMethodManager.SHOW_IMPLICIT)
                }
                assertMinimumKeyboardVisible()
                checkInformationIcon()
                var fieldTop = 0
                onView(minimum).check { view, missing ->
                    if (missing != null) throw missing
                    val surface = view.parent as View
                    fieldTop = IntArray(2).also(surface::getLocationOnScreen)[1]
                }
                onView(info).perform(click())
                assertInformationPopup(maximumBottom = fieldTop)
                screenshot("02-minimum-stock-information")
                dismissInformationPopup()
                assertMinimumKeyboardVisible()
                onView(minimum).check(matches(allOf(withText("1.000"), hasFocus()))).perform(closeSoftKeyboard())
                onView(save).perform(click())

                val added = store.load()!!.single { it.name == name }
                assertEquals(InventoryUnit.KILOGRAM, added.unit)
                assertEquals("0.750", added.quantity.toPlainString())
                assertEquals("1.000", added.household.minimumStock?.toPlainString())
                openSageInventoryDetails(added.id)
                onView(withText("0.750 kg")).check(matches(isDisplayed()))
                onView(withTagValue(equalTo("inventory-edit:${added.id}"))).perform(sageScrollTo(), click())
                assertStepper("0.750", focused = false)
                checkInformationIcon()
                onView(info).perform(sageScrollTo(), click())
                assertInformationPopup()
                dismissInformationPopup()
                onView(minimum).check(matches(withText("1.000")))
                screenshot("03-edit-item")
                onView(quantity).perform(sageScrollTo(), replaceText("1000000"), closeSoftKeyboard())
                onView(save).perform(click())
                onView(quantity).check(matches(hasErrorText(
                    context.getString(R.string.inventory_decimal_quantity_invalid, "999999.999"),
                )))
                assertEquals("0.750", store.load()!!.single { row -> row.id == added.id }.quantity.toPlainString())
                onView(withContentDescription(R.string.sage_close)).perform(click())
                onView(withContentDescription(R.string.sage_close)).perform(click())
                onView(withText(R.string.inventory_low_stock)).perform(sageScrollTo()).check(matches(isDisplayed()))
            }
        } finally {
            assertNotNull(store.update { items -> items.filterNot { it.name == name } })
        }
    }

    @Test fun manualReceiptSelectorsAreSpacedAndStillOpenTheirMenus() {
        ActivityScenario.launch(MainActivity::class.java).use {
            openManual()
            onView(withId(R.id.review_item_0_description)).perform(sageScrollTo(), replaceText("Fresh chicken"))
            chooseUnit("Purchase unit: Not specified")
            onView(withId(R.id.review_item_0_quantity)).perform(replaceText("0.750"), closeSoftKeyboard())
            openAlignedDropdown(withId(R.id.inventory_category), R.id.inventory_category_choices)
            onView(withText("Meat & Seafood")).inRoot(isPlatformPopup()).perform(click())
            assertManualSelectors("Category: Meat & Seafood")
            screenshot("04-manual-receipt")
        }
    }

    @Test fun narrowFormsFitLongValuesAtTwoHundredPercentText() {
        assumeTrue("Requires a 320 dp viewport", context.resources.configuration.screenWidthDp <= 320)
        ActivityScenario.launch(MainActivity::class.java).use { scene ->
            scene.onActivity {
                enlargeSageTestText(it)
            }
            openAdd()
            chooseUnit("Inventory unit: Not specified")
            onView(quantity).perform(sageScrollTo(), click(), replaceText("999999.999"), closeSoftKeyboard())
            assertStepper("999999.999", focused = true)
            screenshot("05-narrow-maximum-quantity")
            onView(withContentDescription(R.string.sage_close)).perform(click())
            openManual()
            chooseUnit("Purchase unit: Not specified")
            onView(withId(R.id.inventory_category)).perform(sageScrollTo())
            assertManualSelectors("Category: Other / Uncategorized")
            screenshot("06-narrow-manual-selectors")
        }
    }

    private fun assertStepper(expected: String, focused: Boolean) {
        onView(quantity).check { view, missing ->
            if (missing != null) throw missing
            val value = view as EditText
            val row = value.parent as ViewGroup
            val minus = row.getChildAt(0)
            val plus = row.getChildAt(2)
            assertEquals(expected, value.text.toString())
            assertEquals(focused, value.isFocused)
            assertTrue(value.currentTextColor == context.getColor(R.color.pantry_on_surface))
            assertEquals(Gravity.CENTER, value.gravity)
            assertEquals(InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL, value.inputType)
            val valueCenter = value.left + value.right
            assertTrue(kotlin.math.abs(valueCenter - (minus.left + minus.right + plus.left + plus.right) / 2) <= 2)
            assertTrue(kotlin.math.abs(value.top + value.bottom - (plus.top + plus.bottom)) <= 2)
            val baseStroke = context.resources.getDimensionPixelSize(R.dimen.pantry_stroke)
            val stroke = if (focused) baseStroke * 2 else baseStroke
            assertEquals(stroke, (value.background.current as LayerDrawable).getLayerHeight(0))
            assertTextFits(value)
        }
    }

    private fun checkInformationIcon() {
        onView(info).check { view, missing ->
            if (missing != null) throw missing
            val field = (view.parent as View).findViewById<View>(R.id.inventory_minimum)
            assertTrue(view.left >= field.right)
            val target = context.resources.getDimensionPixelSize(R.dimen.pantry_touch_target)
            assertTrue(view.width >= target && view.height >= target)
        }
    }

    private fun assertMinimumKeyboardVisible() {
        repeat(25) {
            val keyboardShown = AutoCloseInputStream(
                instrumentation.uiAutomation.executeShellCommand("dumpsys input_method"),
            ).bufferedReader().use { input ->
                "mInputShown=true" in input.readText()
            }
            if (keyboardShown) return
            SystemClock.sleep(100)
        }
        fail("The minimum stock keyboard was not visible")
    }

    private fun assertInformationPopup(maximumBottom: Int = Int.MAX_VALUE) {
        onView(withText(R.string.inventory_minimum_title)).inRoot(isPlatformPopup()).check(matches(isDisplayed()))
        onView(withText(R.string.inventory_minimum_help)).inRoot(isPlatformPopup()).check(matches(isDisplayed()))
            .check { view, missing ->
                if (missing != null) throw missing
                val root = view.rootView
                val bottom = IntArray(2).also(root::getLocationOnScreen)[1] + root.height
                assertTrue("Information popup covers the field or keyboard", bottom <= maximumBottom)
            }
    }

    private fun dismissInformationPopup() =
        onView(withContentDescription(R.string.sage_close)).inRoot(isPlatformPopup()).perform(click())

    private fun assertManualSelectors(categoryLabel: String) {
        for (label in listOf("Purchase unit: kg", categoryLabel)) {
            onView(withText(label)).check { view, missing ->
                if (missing != null) throw missing
                val button = view as TextView
                assertNotNull(button.compoundDrawablesRelative[2])
                assertTextFits(button)
                if (label == categoryLabel) {
                    val fields = button.parent as ViewGroup
                    val unit = fields.getChildAt(fields.indexOfChild(button) - 2) as TextView
                    assertEquals("Purchase unit: kg", unit.text.toString())
                    assertEquals(context.resources.getDimensionPixelSize(R.dimen.pantry_space_2), button.top - unit.bottom)
                }
            }
        }
    }

    private fun assertTextFits(value: TextView) {
        val layout = checkNotNull(value.layout)
        assertEquals(value.length(), layout.getLineEnd(layout.lineCount - 1))
        for (line in 0 until layout.lineCount) {
            assertEquals(0, layout.getEllipsisCount(line))
            assertTrue("Text overflows for ${value.text}", layout.getLineWidth(line) <= layout.width + 1f)
        }
    }

    private fun openAdd() = onView(withId(R.id.inventory_add_item)).perform(sageScrollTo(), click())

    private fun openManual() {
        onView(withId(R.id.home_add_receipt)).perform(click())
        onView(withId(R.id.manual_without_image)).perform(sageScrollTo(), click())
    }

    private fun chooseUnit(label: String) {
        openAlignedDropdown(withText(label), R.id.inventory_sort_choices)
        onView(withText("kg")).inRoot(isPlatformPopup()).perform(click())
    }

    private fun openAlignedDropdown(anchorMatcher: Matcher<View>, listId: Int) {
        val anchorBounds = Rect()
        val windowBounds = Rect()
        val anchor = onView(anchorMatcher).perform(sageScrollTo())
        anchor.check { view, missing ->
            if (missing != null) throw missing
            val field = requireNotNull(view)
            val (x, y) = IntArray(2).also(field::getLocationOnScreen)
            anchorBounds.set(x, y, x + field.width, y + field.height)
            field.getWindowVisibleDisplayFrame(windowBounds)
        }.perform(click())
        onView(withId(listId)).inRoot(isPlatformPopup()).check { view, missing ->
            if (missing != null) throw missing
            val menu = requireNotNull(view)
            val (x, y) = IntArray(2).also(menu::getLocationOnScreen)
            val bounds = Rect(x, y, x + menu.width, y + menu.height)
            val gap = context.resources.getDimensionPixelSize(R.dimen.pantry_dropdown_gap)
            assertEquals(anchorBounds.left, bounds.left)
            assertEquals(anchorBounds.right, bounds.right)
            assertTrue(windowBounds.contains(bounds))
            assertTrue(bounds.top - anchorBounds.bottom == gap || anchorBounds.top - bounds.bottom == gap)
        }
    }

    private fun screenshot(name: String) {
        if (InstrumentationRegistry.getArguments().getString("sage535Screenshots") != "true") return
        instrumentation.waitForIdleSync()
        SystemClock.sleep(450)
        val bitmap = checkNotNull(instrumentation.uiAutomation.takeScreenshot())
        try {
            context.filesDir.resolve("sage535-$name.png").outputStream().use {
                assertTrue(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it))
            }
        } finally {
            bitmap.recycle()
        }
    }
}
