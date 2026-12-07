import groovy.json.JsonSlurper
import java.security.MessageDigest
import org.gradle.api.file.DirectoryProperty
import org.gradle.api.tasks.OutputDirectory
import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

abstract class StageReceiptAssets : Sync() {
    @get:OutputDirectory
    abstract val outputDirectory: DirectoryProperty

    init { into(outputDirectory) }
}

val buildOnDevice = providers.gradleProperty("pantryProofOnDevice").orNull != "false"
val standaloneBuildTypes = listOf("debug", "release", "onDevice", "frozenVerification")
val standaloneApplication = ".ondevice.OnDevicePantryProofApplication"
val repositoryRoot = rootProject.file("../..")
val onDeviceModelAssets = providers.gradleProperty("pantryProofModelAssets")
    .map { repositoryRoot.resolve(it) }
    .orElse(repositoryRoot.resolve("artifacts/on-device"))
val rowRepairRuntime = providers.gradleProperty("pantryProofRuntimeAssets").orNull
    ?.let { repositoryRoot.resolve(it) }
    ?: repositoryRoot.resolve("artifacts/row-repair-runtime")
val rowRepairFiles = listOf("row_repair_model.json", "retailer_resources.json")
val verifyRowRepairRuntime = tasks.register("verifyRowRepairRuntime") {
    inputs.files(rowRepairFiles.map(rowRepairRuntime::resolve))
    doLast {
        for (name in rowRepairFiles) {
            require(rowRepairRuntime.resolve(name).isFile) {
                "Missing fitted receipt asset $name. Provision the row-repair runtime before building the standalone APK."
            }
        }
    }
}
val onDeviceProfileAssets = tasks.register<StageReceiptAssets>("stageOnDeviceReceiptProfile") {
    dependsOn(verifyRowRepairRuntime)
    outputDirectory.set(layout.buildDirectory.dir("generated/onDeviceReceiptProfile"))
    from(rowRepairRuntime) {
        include(rowRepairFiles)
        into("receipt_runtime")
    }
    from(repositoryRoot.resolve("resources/receipt_pricecatcher_kl_v1.json")) { into("receipt_runtime") }
}
val onDeviceOcrManifest = repositoryRoot.resolve("config/on_device_ocr_models_v1.json")
val onDeviceOcrFiles = listOf("detector.onnx", "recognizer.onnx", "characters.json")
val verifyOnDeviceOcr = tasks.register("verifyOnDeviceOcr") {
    inputs.file(onDeviceOcrManifest)
    inputs.files(onDeviceModelAssets.map { root -> onDeviceOcrFiles.map { root.resolve("ocr/$it") } })
    doLast {
        val assets = (JsonSlurper().parse(onDeviceOcrManifest) as Map<*, *>)["assets"] as Map<*, *>
        for (name in onDeviceOcrFiles) {
            val entry = assets[name] as Map<*, *>
            val asset = onDeviceModelAssets.get().resolve("ocr/$name")
            require(asset.isFile && asset.length() == (entry["bytes"] as Number).toLong()) {
                "Missing or incorrect OCR asset $name. Provision the pinned models before assembling onDevice."
            }
            val digest = MessageDigest.getInstance("SHA-256")
            asset.inputStream().use { input ->
                val buffer = ByteArray(64 * 1024)
                var read = input.read(buffer)
                while (read != -1) {
                    digest.update(buffer, 0, read)
                    read = input.read(buffer)
                }
            }
            val actual = digest.digest().joinToString("") { "%02x".format(it) }
            require(actual.equals(entry["sha256"] as String, ignoreCase = true)) {
                "OCR asset $name does not match the pinned SHA-256."
            }
        }
    }
}
val stageOnDeviceOcr = tasks.register<StageReceiptAssets>("stageOnDeviceOcr") {
    dependsOn(verifyOnDeviceOcr)
    outputDirectory.set(layout.buildDirectory.dir("generated/onDeviceOcr"))
    from(onDeviceModelAssets.map { it.resolve("ocr") }) {
        include(onDeviceOcrFiles)
        into("ocr")
    }
}

android {
    namespace = "com.pantryproof.prototype"
    compileSdk = 36
    val t09UsbLoopback = providers.gradleProperty("t09UsbLoopback").orNull == "true"

    buildFeatures {
        buildConfig = true
    }

    defaultConfig {
        applicationId = "com.pantryproof.prototype"
        minSdk = 26
        targetSdk = 36
        versionCode = 1
        versionName = "0.1.0"
        buildConfigField("String", "T09_HOST", "\"10.0.2.2\"")
        buildConfigField("boolean", "FROZEN_RECEIPT_VERIFICATION", "false")

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        testInstrumentationRunnerArguments["clearPackageData"] = "true"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
            manifestPlaceholders["receiptApplication"] =
                if (buildOnDevice) standaloneApplication else "android.app.Application"
            if (buildOnDevice) {
                ndk.abiFilters += "arm64-v8a"
            }
        }

        create("s04Fake") {
            initWith(getByName("debug"))
            applicationIdSuffix = ".s04fake"
        }

        create("t09Live") {
            initWith(getByName("debug"))
            applicationIdSuffix = ".t09live"
            val host = if (t09UsbLoopback) "127.0.0.1" else "10.0.2.2"
            buildConfigField("String", "T09_HOST", "\"$host\"")
            manifestPlaceholders["t09NetworkSecurityConfig"] =
                if (t09UsbLoopback) "@xml/t09_usb_network_security_config" else "@xml/t09_network_security_config"
        }

        create("usbFixture") {
            initWith(getByName("debug"))
            applicationIdSuffix = ".usbfixture"
        }

        if (buildOnDevice) {
            create("onDevice") {
                initWith(getByName("release"))
                applicationIdSuffix = ".ondevice"
                matchingFallbacks += "release"
                signingConfig = signingConfigs.getByName("debug")
                ndk.abiFilters += "arm64-v8a"
            }
            create("frozenVerification") {
                initWith(getByName("onDevice"))
                applicationIdSuffix = ".frozenverification"
                matchingFallbacks += "release"
                buildConfigField("boolean", "FROZEN_RECEIPT_VERIFICATION", "true")
            }
        }

        // The companion and fixture variants inherit the original debug settings above.
        getByName("debug") {
            manifestPlaceholders["receiptApplication"] =
                if (buildOnDevice) standaloneApplication else "android.app.Application"
            if (buildOnDevice) ndk.abiFilters += "arm64-v8a"
        }
    }

    if (gradle.startParameter.projectProperties["s04FakeInstrumentation"] == "true") {
        testBuildType = "s04Fake"
    } else if (gradle.startParameter.projectProperties["t09LiveInstrumentation"] == "true") {
        testBuildType = "t09Live"
    } else if (gradle.startParameter.projectProperties["usbFixtureInstrumentation"] == "true") {
        testBuildType = "usbFixture"
    } else if (gradle.startParameter.projectProperties["releaseInstrumentation"] == "true") {
        testBuildType = "release"
    } else if (buildOnDevice && providers.gradleProperty("pantryProofFrozenVerificationInstrumentation").orNull == "true") {
        testBuildType = "frozenVerification"
        sourceSets.maybeCreate("androidTestFrozenVerification").java.srcDir("src/androidTestOnDevice/java")
    } else if (buildOnDevice && providers.gradleProperty("pantryProofOnDeviceInstrumentation").orNull == "true") {
        testBuildType = "onDevice"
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
    if (buildOnDevice) {
        androidResources.noCompress += "onnx"
        sourceSets.getByName("frozenVerification").manifest.srcFile("src/onDevice/AndroidManifest.xml")
        for (name in listOf("debug", "release", "frozenVerification")) {
            sourceSets.getByName(name).java.srcDir("src/onDevice/java")
        }
    }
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
    if (buildOnDevice) {
        for (buildType in standaloneBuildTypes) {
            val configuration = "${buildType}Implementation"
            add(configuration, project(":ondevice"))
            add(configuration, "com.microsoft.onnxruntime:onnxruntime-android:1.21.1")
            add(configuration, "org.opencv:opencv:4.12.0")
        }
    }
}

if (buildOnDevice) {
    androidComponents.onVariants { variant ->
        if (variant.buildType in standaloneBuildTypes) {
            variant.sources.assets?.addGeneratedSourceDirectory(stageOnDeviceOcr, StageReceiptAssets::outputDirectory)
            variant.sources.assets?.addGeneratedSourceDirectory(onDeviceProfileAssets, StageReceiptAssets::outputDirectory)
        }
    }
}
