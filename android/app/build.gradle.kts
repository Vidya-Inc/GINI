import groovy.json.JsonSlurper

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

val rootVersionFile = rootProject.file("../version.json")
@Suppress("UNCHECKED_CAST")
val versionMeta = JsonSlurper().parse(rootVersionFile) as Map<String, Any>
val appVersionName = versionMeta["version"].toString()
val appVersionCode = (versionMeta["versionCode"] as Number).toInt()
val githubRepoSlug = (System.getenv("GINI_GITHUB_REPO") ?: versionMeta["githubRepo"].toString())
val androidAppId = versionMeta["androidApplicationId"]?.toString() ?: "com.vidya.gini"

android {
    namespace = "com.vidya.gini"
    compileSdk = 35

    defaultConfig {
        applicationId = androidAppId
        minSdk = 26
        targetSdk = 35
        versionCode = appVersionCode
        versionName = appVersionName

        buildConfigField("String", "GINI_GITHUB_REPO", "\"$githubRepoSlug\"")
        buildConfigField("String", "GINI_VERSION_NAME", "\"$appVersionName\"")
        buildConfigField("int", "GINI_VERSION_CODE", appVersionCode.toString())
    }

    val ksPath = System.getenv("GINI_ANDROID_KEYSTORE_PATH") ?: ""
    val ksPass = System.getenv("GINI_ANDROID_KEYSTORE_PASS") ?: ""
    val keyAliasEnv = System.getenv("GINI_ANDROID_KEY_ALIAS") ?: ""
    val keyPassEnv = System.getenv("GINI_ANDROID_KEY_PASS") ?: ""
    val hasReleaseSigning = ksPath.isNotBlank() && file(ksPath).exists() && ksPass.isNotBlank() && keyAliasEnv.isNotBlank()

    signingConfigs {
        if (hasReleaseSigning) {
            create("release") {
                storeFile = file(ksPath)
                storePassword = ksPass
                keyAlias = keyAliasEnv
                keyPassword = keyPassEnv.ifBlank { ksPass }
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
            if (hasReleaseSigning) {
                signingConfig = signingConfigs.getByName("release")
            }
        }
    }

    buildFeatures {
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.browser:browser:1.8.0")
    testImplementation("junit:junit:4.13.2")
}
