package com.pantryproof.prototype

import android.os.SystemClock
import android.security.NetworkSecurityPolicy
import android.view.View
import android.widget.TextView
import androidx.test.core.app.ActivityScenario
import androidx.test.espresso.Espresso.onView
import androidx.test.espresso.action.ViewActions.click
import androidx.test.espresso.assertion.ViewAssertions.matches
import androidx.test.espresso.matcher.ViewMatchers.isDisplayed
import androidx.test.espresso.matcher.ViewMatchers.withId
import androidx.test.espresso.matcher.ViewMatchers.withText
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class UsbFixtureInstrumentedTest {
    @Test fun fixtureProbeReportsSuccessOrMissingForwarding() {
        val args = InstrumentationRegistry.getArguments()
        val expected = when (args.getString("usbFixtureExpected")) {
            "reachable" -> R.string.usb_fixture_pass
            "unreachable" -> R.string.usb_fixture_unreachable
            "unexpected" -> R.string.usb_fixture_unexpected
            else -> error("Set usbFixtureExpected to reachable, unreachable or unexpected")
        }
        val app = InstrumentationRegistry.getInstrumentation().targetContext
        assertEquals("com.pantryproof.prototype.usbfixture", app.packageName)
        val policy = NetworkSecurityPolicy.getInstance()
        assertTrue(policy.isCleartextTrafficPermitted("127.0.0.1"))
        assertFalse(policy.isCleartextTrafficPermitted("10.0.2.2"))
        assertFalse(policy.isCleartextTrafficPermitted("192.168.0.10"))

        ActivityScenario.launch(MainActivity::class.java).use {
            onView(withId(R.id.sage_development_tools)).perform(click())
            onView(withText(R.string.usb_fixture_title)).perform(sageScrollTo(), click())
            onView(withText(R.string.usb_fixture_send)).perform(sageScrollTo(), click())
            val deadline = SystemClock.uptimeMillis() + 10_000
            val result = arrayOf(R.string.usb_fixture_pass, R.string.usb_fixture_unreachable, R.string.usb_fixture_unexpected)
            while (SystemClock.uptimeMillis() < deadline && !onAnyResult(result)) {
                SystemClock.sleep(100)
            }
            onView(withText(expected)).check(matches(isDisplayed()))
        }
    }

    private fun onAnyResult(results: Array<Int>): Boolean {
        var found = false
        onView(withId(android.R.id.content)).check { view, missing ->
            if (missing != null) throw missing
            val expectedText = results.map(view.context::getString)
            val visibleText = ArrayList<View>()
            expectedText.forEach { view.findViewsWithText(visibleText, it, View.FIND_VIEWS_WITH_TEXT) }
            found = visibleText.filterIsInstance<TextView>().any { it.text.toString() in expectedText && it.isShown }
        }
        return found
    }
}
