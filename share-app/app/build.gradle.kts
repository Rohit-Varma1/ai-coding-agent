plugins { id("com.android.application") }
android {
    namespace = "com.rohitvarma.aishare"
    compileSdk = 36
    defaultConfig {
        applicationId = "com.rohitvarma.aishare"
        minSdk = 31
        targetSdk = 36
        versionCode = 1
        versionName = "0.1.0-dev"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}
