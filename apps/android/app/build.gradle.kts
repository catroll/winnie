plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
}

// The APK's default server comes from the build environment, so a
// machine-specific address never lands in the repository. `make android`
// loads it from apps/api/.env.
val defaultServerUrl = providers.environmentVariable("WINNIE_PUBLIC_URL")
    .orElse("https://eqr.hosts.d3v.cn")
    .get()
    .trim()
    .trimEnd('/')
    .ifBlank { "https://eqr.hosts.d3v.cn" }

fun buildConfigString(value: String): String =
    "\"" + value.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

android {
    namespace = "dev.winnie.app"
    compileSdk = 37
    compileSdkMinor = 2

    defaultConfig {
        applicationId = "dev.winnie.app"
        minSdk = 26
        targetSdk = 37
        versionCode = 1
        versionName = "0.1.0"
        buildConfigField("String", "DEFAULT_SERVER_URL", buildConfigString(defaultServerUrl))

        // The wake word needs the native libraries, and the AAR ships four ABIs
        // at ~27 MB each. This is a personal phone build, not a store release:
        // keep the two ABIs that can run it (a 64-bit phone and an x86_64
        // emulator) and drop the 32-bit pair.
        ndk {
            abiFilters += listOf("arm64-v8a", "x86_64")
        }
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    testOptions {
        unitTests {
            isIncludeAndroidResources = true
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    packaging {
        resources {
            excludes += "/META-INF/{AL2.0,LGPL2.1}"
        }
        jniLibs {
            // Only the JNI wrapper is used; the C and C++ API shared libraries
            // exist for other language bindings and would add ~5 MB per ABI.
            excludes += setOf(
                "**/libsherpa-onnx-c-api.so",
                "**/libsherpa-onnx-cxx-api.so",
            )
        }
    }
}

dependencies {
    implementation(project(":senses-audio"))

    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)

    implementation(platform(libs.compose.bom))
    implementation(libs.compose.ui)
    implementation(libs.compose.ui.graphics)
    implementation(libs.compose.ui.tooling.preview)
    implementation(libs.compose.material3)
    // Assistant replies are Markdown; render them as native Compose UI.
    implementation(libs.compose.markdown)
    implementation(libs.compose.markdown.m3)
    debugImplementation(libs.compose.ui.tooling)

    // sherpa-onnx keyword spotting (Apache-2.0). The wake word is detected on
    // the phone, so it costs nothing per wake and no audio leaves the device
    // until a turn follows. The AAR is not on Maven Central and is ~47 MB, so it
    // lives in app/libs (gitignored) and is fetched by `make android-kws`.
    implementation(
        files(
            layout.projectDirectory.file("libs/sherpa-onnx.aar"),
        ),
    )
    implementation(libs.okhttp)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.androidx.work.runtime)

    testImplementation(libs.junit)
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(platform(libs.compose.bom))
    testImplementation(libs.compose.ui.test.junit4)
    testImplementation(libs.robolectric)
    testImplementation(libs.androidx.test.core)
    testImplementation(libs.androidx.test.junit)
    debugImplementation(libs.compose.ui.test.manifest)
}

// Robolectric keeps its SDK jars and download lock under user.home. Build
// sandboxes (and CI images with a read-only home) cannot write there, so give
// the test JVM a writable home inside the Android project. Both APK modules
// share it: the instrumented android-all jar is over 200 MB, and a per-module
// home would download it twice.
tasks.withType<Test>().configureEach {
    val testHome = rootProject.layout.projectDirectory.dir(".test-home").asFile
    doFirst { testHome.mkdirs() }
    systemProperty("user.home", testHome.absolutePath)
    // Robolectric reflects into java.io/java.nio and jdk.internal.access.
    // JDK 25 no longer exports those packages to the unnamed module.
    jvmArgs(
        "--add-opens=java.base/java.io=ALL-UNNAMED",
        "--add-opens=java.base/java.lang=ALL-UNNAMED",
        "--add-opens=java.base/java.nio=ALL-UNNAMED",
        "--add-opens=java.base/java.util=ALL-UNNAMED",
        "--add-opens=java.base/jdk.internal.access=ALL-UNNAMED",
    )
}

// Name the artifact after the product, not the module directory: the hand-off
// instructions and `make android` point at winnie-<buildType>.apk.
androidComponents {
    onVariants { variant ->
        variant.outputs.forEach { output ->
            output.outputFileName.set("winnie-${variant.buildType}.apk")
        }
    }
}
