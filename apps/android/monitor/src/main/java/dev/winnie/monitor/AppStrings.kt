package dev.winnie.monitor

import android.annotation.SuppressLint
import android.content.Context
import androidx.annotation.StringRes

/**
 * String resources for the places that are not Composables: view models and the
 * session layer. Android resolves these against the application context, which
 * follows the system locale, the same locale `stringResource` uses in a screen.
 */
@SuppressLint("StaticFieldLeak")
object AppStrings {

    @Volatile
    private var context: Context? = null

    fun init(context: Context) {
        this.context = context.applicationContext
    }

    fun get(@StringRes id: Int, vararg args: Any): String {
        val resources = requireContext().resources
        return if (args.isEmpty()) {
            resources.getString(id)
        } else {
            resources.getString(id, *args)
        }
    }

    private fun requireContext(): Context =
        context ?: error("AppStrings.init was not called by the Application")
}
