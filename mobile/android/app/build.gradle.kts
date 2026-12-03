import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

val demoReceiptHost = providers.gradleProperty("pantryproofDemoReceiptHost").orElse("").get()
require(demoReceiptHost.isEmpty() || (demoReceiptHost.length <= 253 &&
    Regex("""(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?""")
        .matches(demoReceiptHost))) { "Use a fixed lowercase DNS hostname for the PantryProof demo backend." }

android {
    namespace = "com.pantryproof.prototype"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.pantryproof.prototype"
        minSdk = 26
        targetSdk = 36
        versionCode = 1
        versionName = "0.1.0"
        buildConfigField("String", "DEMO_RECEIPT_HOST", "\"\"")

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        testInstrumentationRunnerArguments["clearPackageData"] = "true"
    }

    buildFeatures {
        buildConfig = true
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
        }

        create("s04Fake") {
            initWith(getByName("debug"))
            applicationIdSuffix = ".s04fake"
        }

        create("t09Live") {
            initWith(getByName("debug"))
            applicationIdSuffix = ".t09live"
        }

        create("usbFixture") {
            initWith(getByName("debug"))
            applicationIdSuffix = ".usbfixture"
        }

        create("fypDemo") {
            initWith(getByName("release"))
            applicationIdSuffix = ".fypdemo"
            signingConfig = signingConfigs.getByName("debug")
            buildConfigField("String", "DEMO_RECEIPT_HOST", "\"$demoReceiptHost\"")
        }
    }

    if (gradle.startParameter.projectProperties["s04FakeInstrumentation"] == "true") {
        testBuildType = "s04Fake"
    } else if (gradle.startParameter.projectProperties["t09LiveInstrumentation"] == "true") {
        testBuildType = "t09Live"
    } else if (gradle.startParameter.projectProperties["usbFixtureInstrumentation"] == "true") {
        testBuildType = "usbFixture"
    } else if (gradle.startParameter.projectProperties["fypDemoInstrumentation"] == "true") {
        testBuildType = "fypDemo"
    } else if (gradle.startParameter.projectProperties["releaseInstrumentation"] == "true") {
        testBuildType = "release"
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    testOptions {
        execution = "ANDROIDX_TEST_ORCHESTRATOR"
    }

    sourceSets.getByName("androidTest").assets.srcDir(
        rootProject.file("../../tests/fixtures/receipt_presentation_v1/review_v1"),
    )
}

kotlin {
    compilerOptions {
        jvmTarget.set(JvmTarget.JVM_17)
    }
}

dependencies {
    implementation("androidx.activity:activity-ktx:1.9.0")
    implementation("com.fasterxml.jackson.core:jackson-core:2.21.8")
    testImplementation("junit:junit:4.13.2")
    androidTestImplementation("androidx.test:runner:1.7.0")
    androidTestImplementation("androidx.test.ext:junit-ktx:1.3.0")
    androidTestImplementation("androidx.test.espresso:espresso-core:3.7.0")
    androidTestImplementation("androidx.test.espresso:espresso-intents:3.7.0")
    androidTestUtil("androidx.test:orchestrator:1.6.1")
}
