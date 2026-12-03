pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}

rootProject.name = "PantryProofAndroid"
include(":app")
if (providers.gradleProperty("pantryProofOnDevice").orNull != "false") {
    include(":ondevice")
}
