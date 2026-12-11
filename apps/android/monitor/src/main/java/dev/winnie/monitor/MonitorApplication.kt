package dev.winnie.monitor

import android.app.Application

class MonitorApplication : Application() {

    lateinit var container: AppContainer
        private set

    override fun onCreate() {
        super.onCreate()
        AppStrings.init(this)
        container = AppContainer(this)
    }
}
