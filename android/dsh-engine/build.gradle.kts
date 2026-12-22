plugins {
    id("com.android.library")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.fourteen.aigirlfriend.dsh"
    ndkVersion = rootProject.ext.ndkVersion
    compileSdk = rootProject.ext.compileSdkVersion

    defaultConfig {
        minSdk = rootProject.ext.minSdkVersion
        consumerProguardFiles("consumer-rules.pro")
    }

    buildTypes {
        release {
            consumerProguardFiles("proguard-rules.pro")
        }
    }
}

dependencies {
    // RN bridge 类型与 DeviceEventEmitter；不内嵌 RN 运行时。
    implementation("com.facebook.react:react-android")
}
