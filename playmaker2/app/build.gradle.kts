plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.arponitis.playmaker2"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.arponitis.playmaker2"
        // minSdk 29 (Android 10): gesture dispatch + overlay + MediaProjection
        // are all mature here; nothing in M0 needs newer APIs unguarded.
        // Android 14+ (API 34) quirks are handled with runtime checks.
        minSdk = 29
        targetSdk = 35
        versionCode = 4
        versionName = "0.4.0-m3"
    }
    buildTypes {
        release { isMinifyEnabled = false }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
}

// Deliberately no AndroidX/Compose in M0: framework Views only, so the
// skeleton builds fast and the interesting code (accessibility, overlay,
// MediaProjection) has zero dependency surface. Revisit in M1/M3.
dependencies {
    implementation(kotlin("stdlib"))
}
