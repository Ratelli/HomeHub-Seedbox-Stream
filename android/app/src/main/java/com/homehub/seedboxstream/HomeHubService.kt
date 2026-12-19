package com.homehub.seedboxstream

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.util.Log
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONObject
import java.util.concurrent.Executors

class HomeHubService : Service() {

    enum class Phase {
        STOPPED, STARTING, RUNNING,
        STOPPING, RESTARTING, ERROR
    }

    companion object {
        const val ACTION_START = "homehub.START"
        const val ACTION_STOP = "homehub.STOP"
        const val ACTION_RESTART = "homehub.RESTART"

        private const val CHANNEL = "homehub_server"
        private const val NOTIFICATION_ID = 18080
        private const val KEY_WANTED = "server_run_requested"
        private const val KEY_RECOVERY = "server_recovery_pending"
        private const val RECOVERY_STABLE_MS = 60_000L

        private val executor = Executors.newSingleThreadExecutor()
        private var generation = 0

        @Volatile
        var phase = Phase.STOPPED
            private set

        @Volatile
        var status = "Servidor parado"
            private set

        @Volatile
        var wakeLockHeld = false
            private set
    }

    private var wakeLock: PowerManager.WakeLock? = null
    private var foreground = false
    private var destroyed = false
    private var instanceGeneration = 0
    private var terminal: Pair<Phase, String>? = null
    private var operationSerial = 0
    private val resultHandler = Handler(Looper.getMainLooper())
    private val recoveryHandler = Handler(Looper.getMainLooper())

    private fun runPreferences() = getSharedPreferences("homehub_settings", MODE_PRIVATE)

    private fun persistRunState(wanted: Boolean, recovering: Boolean): Boolean {
        val ok = runPreferences().edit()
            .putBoolean(KEY_WANTED, wanted)
            .putBoolean(KEY_RECOVERY, recovering)
            .commit()
        if (!ok) Log.e("HomeHubService", "Could not persist server run state")
        return ok
    }

    private fun restartMode(): Int =
        if (foreground && terminal == null && phase != Phase.STOPPING &&
            runPreferences().getBoolean(KEY_WANTED, false)) START_STICKY
        else START_NOT_STICKY

    @Suppress("DEPRECATION")
    private fun recoveryReady(): Boolean {
        if (!runPreferences().getBoolean("storage_setup_completed", false) ||
            !java.io.File(filesDir, "homehub-beta/auth.json").isFile) return false
        return if (Build.VERSION.SDK_INT >= 30) {
            android.os.Environment.isExternalStorageManager()
        } else {
            (Build.VERSION.SDK_INT < 29 || android.os.Environment.isExternalStorageLegacy()) &&
                checkSelfPermission(android.Manifest.permission.READ_EXTERNAL_STORAGE) ==
                    android.content.pm.PackageManager.PERMISSION_GRANTED &&
                checkSelfPermission(android.Manifest.permission.WRITE_EXTERNAL_STORAGE) ==
                    android.content.pm.PackageManager.PERMISSION_GRANTED
        }
    }

    private fun scheduleRecoveryReset() {
        recoveryHandler.removeCallbacksAndMessages(null)
        if (!runPreferences().getBoolean(KEY_RECOVERY, false)) return
        recoveryHandler.postDelayed({
            if (!destroyed && generation == instanceGeneration &&
                phase == Phase.RUNNING && runPreferences().getBoolean(KEY_WANTED, false)) {
                if (persistRunState(true, false)) {
                    Log.i("HomeHubService", "Recovery stability window completed")
                }
            }
        }, RECOVERY_STABLE_MS)
    }

    override fun onCreate() {
        super.onCreate()

        generation++
        instanceGeneration = generation

        if (Build.VERSION.SDK_INT >= 26) {
            val channel = NotificationChannel(
                CHANNEL,
                "Servidor HomeHub",
                NotificationManager.IMPORTANCE_LOW
            )
            getSystemService(NotificationManager::class.java)
                .createNotificationChannel(channel)
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun publish(next: Phase, message: String) {
        status = message
        phase = next
    }

    @android.annotation.SuppressLint("WakelockTimeout")
    private fun acquireLock() {
        val manager = getSystemService(PowerManager::class.java)

        val lock = manager.newWakeLock(
            PowerManager.PARTIAL_WAKE_LOCK,
            "HomeHub:Server"
        )

        lock.setReferenceCounted(false)
        wakeLock = lock
        lock.acquire()
        wakeLockHeld = lock.isHeld
    }

    private fun releaseLock() {
        try {
            wakeLock?.let {
                if (it.isHeld) it.release()
            }
        } finally {
            if (instanceGeneration == generation) {
                wakeLockHeld = wakeLock?.isHeld == true
            }

            if (wakeLock?.isHeld != true) {
                wakeLock = null
            }
        }
    }

    private fun notification(message: String): Notification {

        val openIntent = PendingIntent.getActivity(
            this, 1,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or
                PendingIntent.FLAG_IMMUTABLE
        )

        val stopIntent = PendingIntent.getService(
            this, 2,
            Intent(this, HomeHubService::class.java)
                .setAction(ACTION_STOP),
            PendingIntent.FLAG_UPDATE_CURRENT or
                PendingIntent.FLAG_IMMUTABLE
        )

        val builder = (if (Build.VERSION.SDK_INT >= 26) {
            Notification.Builder(this, CHANNEL)
        } else {
            Notification.Builder(this)
        })
            .setSmallIcon(R.drawable.ic_homehub_notification)
            .setContentTitle("HomeHub")
            .setContentText(message)
            .setContentIntent(openIntent)
            .setOngoing(true)
            .setOnlyAlertOnce(true)

        if (phase == Phase.RUNNING) {
            builder.addAction(
                Notification.Action.Builder(
                    android.R.drawable.ic_menu_close_clear_cancel,
                    "Parar servidor",
                    stopIntent
                ).build()
            )
        }

        return builder.build()
    }

    private fun updateNotification(message: String) {
        getSystemService(NotificationManager::class.java)
            .notify(NOTIFICATION_ID, notification(message))
    }

    override fun onStartCommand(
        intent: Intent?,
        flags: Int,
        startId: Int
    ): Int {

        val recovering = intent == null
        if (recovering) {
            if (foreground) return restartMode()
            val prefs = runPreferences()
            if (!prefs.getBoolean(KEY_WANTED, false)) {
                stopSelf()
                return START_NOT_STICKY
            }
            if (prefs.getBoolean(KEY_RECOVERY, false) || !recoveryReady()) {
                finishService(Phase.ERROR, "Recuperação automática interrompida. Inicie o servidor manualmente.")
                Log.w("HomeHubService", "Automatic recovery refused: pending attempt or setup incomplete")
                return START_NOT_STICKY
            }
        }

        val action = if (recovering) ACTION_START else intent?.action

        when (action) {

            ACTION_START -> {
                if (foreground) return restartMode()

                publish(
                    Phase.STARTING,
                    if (recovering) "Recuperando servidor..." else "Inicializando servidor..."
                )

                try {
                    val type = if (Build.VERSION.SDK_INT >= 34) {
                        ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
                    } else {
                        0
                    }

                    if (Build.VERSION.SDK_INT >= 29) {
                        startForeground(NOTIFICATION_ID, notification(status), type)
                    } else {
                        startForeground(NOTIFICATION_ID, notification(status))
                    }

                    foreground = true
                    check(persistRunState(true, recovering)) { "Could not persist server run state" }
                    if (recovering) Log.i("HomeHubService", "Automatic recovery requested by Android")
                    acquireLock()
                    runOperation(ACTION_START, recovering)

                } catch (error: Throwable) {
                    finishService(
                        Phase.ERROR,
                        "Erro na inicializacao: $error"
                    )
                }
            }

            ACTION_STOP, ACTION_RESTART -> {

                if (action == ACTION_STOP) {
                    persistRunState(false, false)
                    recoveryHandler.removeCallbacksAndMessages(null)
                    if (!foreground) {
                        terminal = Phase.STOPPED to "Servidor parado"
                        stopSelf()
                        return START_NOT_STICKY
                    }
                    if (terminal != null || phase == Phase.STOPPING) return START_NOT_STICKY
                    publish(Phase.STOPPING, "Encerrando servidor...")
                } else {
                    if (!foreground) {
                        terminal = Phase.STOPPED to "Servidor parado"
                        stopSelf()
                        return START_NOT_STICKY
                    }
                    if (terminal != null || phase != Phase.RUNNING) return restartMode()
                    publish(Phase.RESTARTING, "Reiniciando servidor...")
                }

                updateNotification(status)
                runOperation(action)
            }

            else -> {
                if (!foreground) stopSelf()
            }
        }

        return restartMode()
    }

    private fun startPython(recovering: Boolean): String {

        synchronized(Python::class.java) {
            if (!Python.isStarted()) {
                Python.start(AndroidPlatform(applicationContext))
            }
        }

        val result = Python.getInstance()
            .getModule("homehub_probe")
            .callAttr("health_check", applicationContext, recovering)
            .toString()

        return JSONObject(result).toString(4)
    }

    private fun stopPython() {
        if (Python.isStarted()) {
            Python.getInstance()
                .getModule("homehub_probe")
                .callAttr("stop_server")
        }
    }

    private fun runOperation(action: String, recovering: Boolean = false) {

        val operation = ++operationSerial
        recoveryHandler.removeCallbacksAndMessages(null)
        executor.execute {

            var result = ""
            var failure: Throwable? = null

            try {
                if (action != ACTION_START) {
                    stopPython()
                }

                if (action != ACTION_STOP) {
                    result = startPython(recovering)
                }

            } catch (error: Throwable) {
                failure = error

                try {
                    stopPython()
                } catch (cleanup: Throwable) {
                    error.addSuppressed(cleanup)
                }

                Log.e("HomeHubService", "Operation failed", error)
            }

            resultHandler.post {

                if (!destroyed && generation == instanceGeneration &&
                    operation == operationSerial) {

                    when {
                        failure != null -> finishService(
                            Phase.ERROR,
                            "Erro: $failure"
                        )

                        action == ACTION_STOP -> finishService(
                            Phase.STOPPED,
                            "Servidor parado"
                        )

                        else -> {
                            publish(
                                Phase.RUNNING,
                                "Servidor em funcionamento!\n\n$result"
                            )

                            updateNotification(
                                "Servidor ativo - Porta 18080"
                            )
                            scheduleRecoveryReset()
                        }
                    }
                }
            }
        }
    }

    private fun finishService(next: Phase, message: String) {

        terminal = next to message
        recoveryHandler.removeCallbacksAndMessages(null)
        persistRunState(false, false)

        try {
            releaseLock()
        } catch (error: Throwable) {
            terminal = Phase.ERROR to "Erro no Wake Lock: $error"
            Log.e("HomeHubService", "Wake lock release failed", error)
        }

        stopSelf()
    }

    override fun onDestroy() {

        destroyed = true
        recoveryHandler.removeCallbacksAndMessages(null)

        if (foreground) {
            stopForeground(STOP_FOREGROUND_REMOVE)
        }

        val finalState = terminal

        if (finalState != null) {

            if (generation == instanceGeneration) {
                publish(finalState.first, finalState.second)
            }

        } else {

            if (generation == instanceGeneration) {
                publish(Phase.STOPPING, "Encerrando servidor...")
            }

            executor.execute {

                var failure: Throwable? = null

                try {
                    stopPython()
                } catch (error: Throwable) {
                    failure = error
                    Log.e("HomeHubService", "Shutdown failed", error)
                }

                resultHandler.post {

                    try {
                        releaseLock()
                    } catch (error: Throwable) {
                        failure = error
                    }

                    if (generation == instanceGeneration) {
                        if (failure == null) {
                            publish(Phase.STOPPED, "Servidor parado")
                        } else {
                            publish(Phase.ERROR, "Erro ao parar: $failure")
                        }
                    }
                }
            }
        }

        super.onDestroy()
    }
}
