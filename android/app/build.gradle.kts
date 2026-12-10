plugins {
    id("com.chaquo.python")
    alias(libs.plugins.android.application)
}

android {
    namespace = "com.homehub.seedboxstream"
    compileSdk {
        version = release(36)
    }

    defaultConfig {
        ndk {
            abiFilters += listOf("arm64-v8a")
        }

        applicationId = "com.homehub.seedboxstream"
        minSdk = 29
        targetSdk = 36
        versionCode = 52
        versionName = "0.1.0-beta"

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    packaging {
        jniLibs {
            useLegacyPackaging = true
            keepDebugSymbols += "**/libtransmission_daemon.so"
            keepDebugSymbols += "**/libminidlna_daemon.so"
        }
    }

    buildTypes {
        release {
            optimization {
                enable = false
            }
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_11
        targetCompatibility = JavaVersion.VERSION_11
    }
}

dependencies {
    implementation(libs.androidx.activity.ktx)
    implementation(libs.androidx.appcompat)
    implementation(libs.androidx.constraintlayout)
    implementation(libs.androidx.core.ktx)
    implementation(libs.material)
    testImplementation(libs.junit)
    androidTestImplementation(libs.androidx.espresso.core)
    androidTestImplementation(libs.androidx.junit)
}

chaquopy {
    defaultConfig {
        version = "3.14"

        pip {
            install("Flask==3.1.3")
            install("cheroot==11.1.2")
            install("more-itertools==11.2.1")
            install("jaraco.functools==4.6.0")
            install("qrcode==8.2")
        }
        providers.environmentVariable("HOMEHUB_BUILD_PYTHON").orNull?.let { buildPython(it) }
    }
}
