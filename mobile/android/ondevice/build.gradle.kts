plugins {
    id("com.android.library")
    id("com.chaquo.python") version "17.2.0"
}

android {
    namespace = "com.pantryproof.embedded"
    compileSdk = 36

    defaultConfig {
        minSdk = 26
        ndk.abiFilters += "arm64-v8a"
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

val receiptPython = layout.buildDirectory.dir("generated/receiptPython")
val stageReceiptPython = tasks.register<Sync>("stageReceiptPython") {
    from(rootProject.file("../..")) {
        include(listOf(
            "__init__", "backend_local_image_receipt_v0", "baseline_b1", "baseline_b3",
            "baseline_date_span", "baseline_item_boundaries", "contracts",
            "gate_c_live_source_gate_v0", "gate_c_source_gate_v0", "layout_b2", "ocr_adapter",
            "on_device_receipt", "operational_receipt_method_v1", "real_receipt_http_service_v1",
        ).map { "pipeline/$it.py" })
        include("pipeline/presentation_v1/*.py", "pipeline/proposed/*.py")
        include(listOf(
            "__init__", "exclusion_ledger", "manifest_schema", "manifest_validation", "prediction_adapters",
            "prediction_schema", "prediction_validation", "receipt_join_schema", "receipt_join_validation",
            "reference_schema", "reference_validation", "research_policy_v0", "research_runner_v0",
            "row_alignment_schema", "row_alignment_validation",
        ).map { "evaluation/$it.py" })
    }
    into(receiptPython)
}

chaquopy {
    defaultConfig {
        version = "3.13"
        pyc.src = false
    }
    sourceSets.getByName("main").srcDir(receiptPython)
}

tasks.matching { it.name.startsWith("merge") && it.name.endsWith("PythonSources") }.configureEach {
    dependsOn(stageReceiptPython)
}
