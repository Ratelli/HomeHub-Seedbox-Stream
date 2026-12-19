package com.homehub.seedboxstream

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log

class BootReceiver : BroadcastReceiver() {

    override fun onReceive(
        context: Context,
        intent: Intent
    ) {

        if (android.os.Process.is64Bit() && android.os.Build.VERSION.SDK_INT < 29) return
        if (intent.action != Intent.ACTION_BOOT_COMPLETED) {
            return
        }

        val preferences = context.getSharedPreferences(
            "homehub_settings",
            Context.MODE_PRIVATE
        )

        if (!preferences.getBoolean("boot_enabled", false)) {
            Log.i("HomeHubBoot", "Autostart disabled")
            return
        }

        if (!preferences.getBoolean("storage_setup_completed", false)) {
            Log.i("HomeHubBoot", "Initial storage setup not completed")
            return
        }

        if (!java.io.File(
                context.filesDir,
                "homehub-beta/auth.json"
            ).isFile
        ) {
            Log.i("HomeHubBoot", "Administrator not configured")
            return
        }

        try {
            val serviceIntent = Intent(
                context,
                HomeHubService::class.java
            ).setAction(HomeHubService.ACTION_START)

            if (android.os.Build.VERSION.SDK_INT >= 26) {
                context.startForegroundService(serviceIntent)
            } else {
                context.startService(serviceIntent)
            }

            Log.i("HomeHubBoot", "Server startup requested")

        } catch (error: Exception) {
            Log.e("HomeHubBoot", "Autostart failed", error)
        }
    }
}
