plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
}

// A separate module, not a product flavor of the assistant client: the client's
// data layer is coupled to chat, phone sync and push, and a flavor would still
// compile all of it into this APK. The camera contract is small enough to keep
// here, and the two apps can then evolve without dragging each other's
// permissions or dependencies along.

// Same contract as the assistant client: the default server comes from the
// build environment so a machine-specific address never lands in the
// repository. `make android-monitor` loads it from apps/api/.env.
val defaultServerUrl = providers.environmentVariable("WINNIE_PUBLIC_URL")
    .orElse("https://eqr.hosts.d3v.cn")
    .get()
    .trim()
    .trimEnd('/')
    .ifBlank { "https://eqr.hosts.d3v.cn" }

fun buildConfigString(value: String): String =
    "\"" + value.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

android {
    namespace = "dev.winnie.monitor"
    compileSdk = 37
    compileSdkMinor = 2

    defaultConfig {
        // A different applicationId means this APK installs beside the
        // assistant client instead of replacing it. The two keep separate
        // Keystore aliases and preferences.
        applicationId = "dev.winnie.monitor"
        minSdk = 26
        targetSdk = 37
        versionCode = 1
        versionName = "0.1.0"
        buildConfigField("String", "DEFAULT_SERVER_URL", buildConfigString(defaultServerUrl))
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
    debugImplementation(libs.compose.ui.tooling)

    // No microphone, no wake word, no Markdown, no WorkManager: the monitor
    // only needs HTTP, JSON and Compose.
    implementation(libs.okhttp)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.kotlinx.coroutines.android)

    testImplementation(libs.junit)
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(platform(libs.compose.bom))
    testImplementation(libs.compose.ui.test.junit4)
    testImplementation(libs.robolectric)
    testImplementation(libs.androidx.test.core)
    testImplementation(libs.androidx.test.junit)
    debugImplementation(libs.compose.ui.test.manifest)
}

// Share one Robolectric home with the assistant client: the instrumented
// android-all jar is over 200 MB, and its download is the slowest part of a
// first test run. JDK 25 needs the same module opens as the other module.
tasks.withType<Test>().configureEach {
    val testHome = rootProject.layout.projectDirectory.dir(".test-home").asFile
    doFirst { testHome.mkdirs() }
    systemProperty("user.home", testHome.absolutePath)
    jvmArgs(
        "--add-opens=java.base/java.io=ALL-UNNAMED",
        "--add-opens=java.base/java.lang=ALL-UNNAMED",
        "--add-opens=java.base/java.nio=ALL-UNNAMED",
        "--add-opens=java.base/java.util=ALL-UNNAMED",
        "--add-opens=java.base/jdk.internal.access=ALL-UNNAMED",
    )
}

// Name the artifact after the product, not the module directory: the hand-off
// instructions and `make android-monitor` point at ciwo-<buildType>.apk.
androidComponents {
    onVariants { variant ->
        variant.outputs.forEach { output ->
            output.outputFileName.set("ciwo-${variant.buildType}.apk")
        }
    }
}
