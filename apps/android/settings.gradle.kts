pluginManagement {
    repositories {
        google {
            content {
                includeGroupByRegex("com\\.android.*")
                includeGroupByRegex("com\\.google.*")
                includeGroupByRegex("androidx.*")
            }
        }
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

rootProject.name = "Winnie"
include(":app")
// The camera monitor is a separate APK: it ships only sign-in and the room
// camera, so it can be installed next to the assistant client without the
// wake-word library, phone permissions or a 70 MB download.
include(":monitor")
// The live-audio transport and call UI are shared by both APKs; the microphone
// and speaker code must not exist twice.
include(":senses-audio")
