// No AndroidX or other libraries: one activity, one service, plain Canvas and AudioTrack.
plugins {
    id("com.android.application")
}

android {
    namespace = "dev.podbay"
    compileSdk = providers.gradleProperty("hal.compileSdk").get().toInt()
    buildToolsVersion = providers.gradleProperty("hal.buildTools").get()
    defaultConfig {
        applicationId = "dev.podbay"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "0.1"
    }
}
