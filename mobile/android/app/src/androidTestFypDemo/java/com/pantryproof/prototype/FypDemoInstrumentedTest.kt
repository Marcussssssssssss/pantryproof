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
import androidx.test.core.app.ActivityScenario
import androidx.test.espresso.Espresso.onView
import androidx.test.espresso.action.ViewActions.click
import androidx.test.espresso.assertion.ViewAssertions.doesNotExist
import androidx.test.espresso.assertion.ViewAssertions.matches
import androidx.test.espresso.intent.Intents
import androidx.test.espresso.intent.matcher.IntentMatchers.hasAction
import androidx.test.espresso.matcher.ViewMatchers.isDisplayed
import androidx.test.espresso.matcher.ViewMatchers.withId
import androidx.test.espresso.matcher.ViewMatchers.withText
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.io.File
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class FypDemoInstrumentedTest {
    @Test fun configuredPreviewUsesReceiptProcessingAndKeepsManualEntry() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext
        assertEquals("com.pantryproof.prototype.fypdemo", app.packageName)
        assertEquals(0, app.applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE)
        val permissions = app.packageManager.getPackageInfo(app.packageName, PackageManager.GET_PERMISSIONS)
            .requestedPermissions.orEmpty().toSet()
        assertTrue(Manifest.permission.INTERNET in permissions)
        assertFalse(NetworkSecurityPolicy.getInstance().isCleartextTrafficPermitted)
        assertTrue(BuildConfig.DEMO_RECEIPT_HOST.endsWith(".invalid"))

        val image = File.createTempFile("demo-receipt-", ".png", app.cacheDir)
        val bitmap = Bitmap.createBitmap(120, 180, Bitmap.Config.ARGB_8888)
        try {
            image.outputStream().use { assertTrue(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) }
        } finally {
            bitmap.recycle()
        }
        Intents.init()
        try {
            val picker = if (Build.VERSION.SDK_INT >= 33) MediaStore.ACTION_PICK_IMAGES else Intent.ACTION_OPEN_DOCUMENT
            Intents.intending(hasAction(picker))
                .respondWith(ActivityResult(Activity.RESULT_OK, Intent().setData(Uri.fromFile(image))))
            ActivityScenario.launch(MainActivity::class.java).use {
                onView(withId(R.id.inventory_summary)).check(matches(withText("0 items")))
                onView(withId(R.id.sage_development_tools)).check(doesNotExist())
                onView(withId(R.id.home_add_receipt)).perform(click())
                onView(withId(R.id.add_use_demo)).check(doesNotExist())
                onView(withId(R.id.add_import_image)).perform(sageScrollTo(), click())
                onView(withId(R.id.preview_selected_image)).check(matches(isDisplayed()))
                onView(withText(R.string.selected_processing_action)).check(doesNotExist())
                onView(withId(R.id.preview_process_selected)).check(matches(withText(R.string.demo_process_receipt)))
                    .perform(click())
                onView(withText(R.string.demo_receipt_access_title)).check(matches(isDisplayed()))
                onView(withId(android.R.id.button2)).perform(click())
                onView(withId(R.id.preview_continue)).perform(sageScrollTo(), click())
                onView(withId(R.id.manual_review_action)).check(matches(isDisplayed()))
            }
        } finally {
            Intents.release()
            image.delete()
        }
    }
}
