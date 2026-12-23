package com.homehub.seedboxstream

import android.Manifest
import android.app.AlertDialog
import android.text.InputType
import android.widget.EditText
import android.widget.Toast
import android.view.WindowManager
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.File
import android.app.ActivityManager
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.drawable.GradientDrawable
import android.content.ClipboardManager
import android.content.ClipData
import android.net.Uri
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import android.os.SystemClock
import android.view.Gravity
import android.view.View
import android.widget.ImageView
import org.json.JSONArray
import org.json.JSONObject
import android.graphics.Color
import android.net.ConnectivityManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.widget.Button
import android.widget.Switch
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.enableEdgeToEdge
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import java.net.Inet4Address

class MainActivity : AppCompatActivity() {

    private lateinit var localImportButton: Button

    private lateinit var treeImportButton: Button
    private lateinit var importMeter: android.widget.ProgressBar
    private lateinit var cancelImport: Button
    @Volatile private var cancelTree = false

    private fun pickLocalTree() {
        if (setupInProgress || nativeWorking || HomeHubService.phase != HomeHubService.Phase.STOPPED) return
        try {
            val picker = Intent(Intent.ACTION_OPEN_DOCUMENT_TREE).apply {
                putExtra(Intent.EXTRA_LOCAL_ONLY, true)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            startActivityForResult(picker, 314)
        } catch (_: Exception) {
            storageStatus.text = "Seletor de pastas indisponível neste Android. Use Enviar pasta no navegador."
        }
    }

    private fun confirmLocalTree(uri: Uri) {
        require(uri.scheme == "content" && uri.authority == "com.android.externalstorage.documents")
        val id = DocumentsContract.getTreeDocumentId(uri)
        val volume = id.substringBefore(':')
        val path = id.substringAfter(':', "")
        require(volume.matches(Regex("[a-zA-Z0-9-]{1,64}")) && !volume.equals("primary", true))
        require(path.isNotBlank() && path.none { it.isISOControl() })
        val name = path.substringAfterLast('/')
        AlertDialog.Builder(this).setTitle("Copiar pasta do HD?")
            .setMessage("HD $volume\n$path\n\nSelecione a pasta com o mesmo nome da raiz do torrent. A cópia incluirá $name e suas subpastas. Deixe o .torrent fora dela.\n\nAté 5.000 arquivos e 200 GiB. O original será preservado. É necessário espaço para outra cópia. Mantenha a tela aberta e o HD conectado.")
            .setPositiveButton("Copiar") { _, _ -> copyLocalFile(uri, volume, name, id) }
            .setNegativeButton("Cancelar", null).show()
    }

    // Only descendants of the system picker grant can be enumerated or opened.
    inner class TreeInput(private val uri: Uri, private val root: String) {
        private fun validate(id: String) {
            require(id == root || id.startsWith("$root/"))
            require(id.substringAfter(':').split('/').none { it.isEmpty() || it == "." || it == ".." })
        }

        fun childrenJson(parent: String, remaining: Int): String {
            validate(parent)
            val query = DocumentsContract.buildChildDocumentsUriUsingTree(uri, parent)
            val columns = arrayOf(Document.COLUMN_DOCUMENT_ID, Document.COLUMN_DISPLAY_NAME,
                Document.COLUMN_MIME_TYPE, Document.COLUMN_SIZE)
            val rows = JSONArray()
            requireNotNull(contentResolver.query(query, columns, null, null, null)).use { c ->
                while (c.moveToNext()) {
                    require(rows.length() < remaining && !stopRequested())
                    val key = requireNotNull(c.getString(0))
                    val label = requireNotNull(c.getString(1))
                    require(key == "$parent/$label" && '/' !in label)
                    validate(key)
                    val dir = c.getString(2) == Document.MIME_TYPE_DIR
                    require(dir || !c.isNull(3))
                    rows.put(JSONArray().put(key).put(label).put(dir).put(if (dir) 0L else c.getLong(3)))
                }
                require(!c.extras.getBoolean(DocumentsContract.EXTRA_LOADING, false))
            }
            return rows.toString()
        }

        fun openReadFd(key: String): Int {
            validate(key)
            require(key != root && !stopRequested())
            val doc = DocumentsContract.buildDocumentUriUsingTree(uri, key)
            return requireNotNull(contentResolver.openFileDescriptor(doc, "r")).use { it.detachFd() }
        }

        fun stopRequested(): Boolean = cancelTree || isFinishing || isDestroyed ||
            HomeHubService.phase != HomeHubService.Phase.STOPPED

        fun reportCopy(percent: Int, message: String) {
            runOnUiThread {
                if (setupInProgress && !isDestroyed && !isFinishing && !cancelTree) {
                    importMeter.isIndeterminate = false
                    importMeter.progress = percent
                    storageStatus.text = message
                }
            }
        }
    }

    private fun pickLocalFile() {
        if (setupInProgress || nativeWorking || HomeHubService.phase != HomeHubService.Phase.STOPPED) return
        val picker = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = "*/*"
            putExtra(Intent.EXTRA_LOCAL_ONLY, true)
        }
        try {
            startActivityForResult(picker, 313)
        } catch (_: Exception) {
            storageStatus.text = "Seletor do Android indisponível. Use o envio pelo navegador ou o utilitário para PC."
        }
    }

    private fun confirmLocalFile(uri: Uri) {
        if (uri.scheme != "content" || uri.authority != "com.android.externalstorage.documents" ||
            !android.provider.DocumentsContract.isDocumentUri(this, uri)) {
            storageStatus.text = "Selecione o arquivo no HD pelo seletor de armazenamento do Android."
            return
        }
        val id = android.provider.DocumentsContract.getDocumentId(uri)
        val volume = id.substringBefore(':')
        val name = id.substringAfter(':', "").substringAfterLast('/')
        if (!volume.matches(Regex("[a-zA-Z0-9-]{1,64}")) || volume == "primary" ||
            name.isBlank() || name.endsWith(".torrent", true) || name.any { it.isISOControl() }) {
            storageStatus.text = "Selecione o conteúdo original no volume externo."
            return
        }
        AlertDialog.Builder(this).setTitle("Criar cópia independente?")
            .setMessage("Arquivo: $name\nHD: $volume\n\nO original será preservado. É necessário espaço para outra cópia. Mantenha a tela aberta até terminar. Nenhum torrent será iniciado.")
            .setPositiveButton("Copiar") { _, _ -> copyLocalFile(uri, volume, name) }
            .setNegativeButton("Cancelar", null).show()
    }

    fun updateProgress(value: Int) {
        runOnUiThread {
            if (!isFinishing && !isDestroyed && setupInProgress) {
                importMeter.isIndeterminate = false
                importMeter.progress = value
                storageStatus.text = if (value < 50) "Copiando no HD · $value% do total" else "Conferindo no HD · $value% do total"
            }
        }
    }

    private fun copyLocalFile(uri: Uri, volume: String, name: String, treeId: String? = null) {
        if (setupInProgress || nativeWorking || HomeHubService.phase != HomeHubService.Phase.STOPPED) return
        setupInProgress = true
        cancelTree = false
        importMeter.visibility = View.VISIBLE
        importMeter.isIndeterminate = true
        cancelImport.visibility = if (treeId != null) View.VISIBLE else View.GONE
        cancelImport.isEnabled = true
        storageStatus.text = if (treeId != null) "Conferindo a pasta e o espaço no HD…" else "Abrindo arquivo do HD…"
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        renderState()
        val context = applicationContext
        Thread {
            val message = try {
                synchronized(Python::class.java) {
                    if (!Python.isStarted()) Python.start(AndroidPlatform(context))
                }
                if (treeId != null) {
                    Python.getInstance().getModule("homehub_web.local_import")
                        .callAttr("import_tree", context, volume, treeId, TreeInput(uri, treeId)).toString()
                } else requireNotNull(context.contentResolver.openFileDescriptor(uri, "r")).use { input ->
                    Python.getInstance().getModule("homehub_web.local_import")
                        .callAttr("import_document", context, input.fd, volume, name, this@MainActivity).toString()
                }
            } catch (_: Exception) {
                "Não foi possível concluir a cópia local. Confira o HD e o acesso ao arquivo."
            }
            runOnUiThread {
                if (!isDestroyed && !isFinishing) {
                    window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                    setupInProgress = false
                    importMeter.visibility = View.GONE
                    cancelImport.visibility = View.GONE
                    storageStatus.text = message
                    renderState()
                    AlertDialog.Builder(this).setTitle("Importação local").setMessage(message)
                        .setPositiveButton("Fechar", null).show()
                }
            }
        }.start()
    }

    private var setupInProgress = false
    private var pendingStorageStart = false
    private var guideDialog: AlertDialog? = null
    private var guideRefresh: (() -> Unit)? = null
    private var miuiLockNotice: LinearLayout? = null
    private lateinit var bootSwitch: Switch
    private lateinit var storageStatus: TextView
    private lateinit var storageAuthorizeButton: Button
    private lateinit var storagePrepareButton: Button

    private val handler = Handler(Looper.getMainLooper())

    private lateinit var statusView: TextView
    private lateinit var masterTitle: TextView
    private lateinit var masterPanel: LinearLayout
    private lateinit var addressView: TextView
    private lateinit var startButton: Button
    private lateinit var stopButton: Button
    private lateinit var restartButton: Button

    private data class ServiceCard(val status: TextView, val buttons: Map<String, Button>)
    private val serviceCards = mutableMapOf<String, ServiceCard>()
    private val serviceStates = mutableMapOf<String, String>()
    private lateinit var dashboardButton: Button
    private lateinit var copyButton: Button
    private lateinit var qrView: ImageView
    private lateinit var qrHint: TextView
    private var qrAddress: String? = null
    private var lastPoll = 0L
    private var nativeBusy = false
    private var nativeWorking = false
    private var visible = false
    private var lastPhase: HomeHubService.Phase? = null
    private val panel = Color.parseColor("#1c2739")
    private val muted = Color.parseColor("#94A3B8")
    private val white = Color.parseColor("#F1F5F9")

    private val green = Color.parseColor("#34D399")
    private val blue = Color.parseColor("#22D3EE")

    private val refresh = object : Runnable {
        override fun run() {
            renderState()
            handler.postDelayed(this, 1000)
        }
    }

    @Suppress("DEPRECATION")
    override fun onCreate(savedInstanceState: Bundle?) {

        super.onCreate(savedInstanceState)
        if (android.os.Process.is64Bit() && Build.VERSION.SDK_INT < 29) {
            android.widget.Toast.makeText(this,"ARM64 requer Android 10+",android.widget.Toast.LENGTH_LONG).show()
            finish()
            return
        }
        pendingStorageStart = savedInstanceState?.getBoolean("pending_storage_start") ?: false
        enableEdgeToEdge(statusBarStyle = androidx.activity.SystemBarStyle.dark(Color.TRANSPARENT), navigationBarStyle = androidx.activity.SystemBarStyle.dark(Color.TRANSPARENT))

        val taskColor = Color.parseColor("#030B24")

        if (Build.VERSION.SDK_INT >= 33) {
            setTaskDescription(
                ActivityManager.TaskDescription.Builder()
                    .setLabel("HomeHub")
                    .setIcon(R.drawable.homehub_task_icon)
                    .setPrimaryColor(taskColor)
                    .build()
            )
        } else {
            val bitmap = BitmapFactory.decodeResource(
                resources,
                R.drawable.homehub_task_icon
            )

            setTaskDescription(
                ActivityManager.TaskDescription(
                    "HomeHub",
                    bitmap,
                    taskColor
                )
            )
        }

        val info = packageManager.getPackageInfo(packageName, 0)
        val screen = ScrollView(this).apply {
            setBackgroundColor(Color.parseColor("#0D1522"))
            isFillViewport = true
        }
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(12), dp(10), dp(12), dp(16))
        }
        val brand = LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
            orientation = LinearLayout.HORIZONTAL
        }
        brand.addView(ImageView(this).apply {
            setImageResource(R.drawable.homehub_task_icon)
            contentDescription = "HomeHub"
        }, LinearLayout.LayoutParams(dp(44), dp(44)))
        val brandText = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(12), 0, 0, 0)
        }
        text(brandText, "HomeHub", 22f, white, true)
        text(brandText, "Seedbox & Stream", 14f, muted)
        brand.addView(brandText)
        layout.addView(brand)

        val master = section(layout, "")
        masterPanel = master
        masterTitle = text(master, "Servidor parado", 17f, muted, true)
        statusView = text(master, "Wake Lock: Inativo", 13f, muted)
        startButton = control("Iniciar servidor") { sendAction(HomeHubService.ACTION_START) }
        stopButton = control("Parar") { confirmMaster(HomeHubService.ACTION_STOP, "Parar todos os serviços?") }
        restartButton = control("Reiniciar") { confirmMaster(HomeHubService.ACTION_RESTART, "Reiniciar todos os serviços?") }
        val masterActions = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        master.addView(masterActions)
        for (button in listOf(startButton, stopButton, restartButton)) masterActions.addView(button, LinearLayout.LayoutParams(0, -2, 1f).apply { marginEnd = dp(4) })
        if (isMiuiDevice()) {
            val notice = section(layout, "Proteção recomendada")
            miuiLockNotice = notice
            text(notice, "Ative o cadeado do HomeHub nos aplicativos recentes para reduzir o risco de interrupção do servidor.", 13f, Color.parseColor("#FBBF24"))
            dialogButton(notice, "Como ativar e confirmar") { showGuide(false) }
            refreshMiuiLockNotice()
        }
        val access = section(layout, "Acessar Dashboard")
        val accessRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        access.addView(accessRow)
        val addressColumn = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(8), 0, 0, 0) }
        text(addressColumn, "Endereço da rede local", 12f, muted)
        addressView = text(addressColumn, "Servidor indisponível", 13f, blue, true)
        qrView = ImageView(this).apply {
            contentDescription = "QR Code de acesso ao Dashboard"
            scaleType = ImageView.ScaleType.FIT_CENTER
            visibility = View.GONE
        }
        accessRow.addView(qrView, LinearLayout.LayoutParams(dp(88), dp(88)).apply { topMargin = dp(5); bottomMargin = dp(5) })
        accessRow.addView(addressColumn, LinearLayout.LayoutParams(0, -2, 1f))
        qrHint = text(addressColumn, "Inicie o servidor para acessar.", 13f, muted)
        dashboardButton = control("Abrir Dashboard") { openDashboard() }
        addressView.setOnClickListener { openDashboard() }
        val accessActions = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        access.addView(accessActions)
        accessActions.addView(dashboardButton, LinearLayout.LayoutParams(0, -2, 2f).apply { marginEnd = dp(4) })
        copyButton = control("Copiar") {
            val ip = localAddress()
            if (HomeHubService.phase == HomeHubService.Phase.RUNNING && ip != null) {
                getSystemService(ClipboardManager::class.java)?.setPrimaryClip(
                    ClipData.newPlainText("HomeHub", "http://$ip:18080/"))
                Toast.makeText(this, "Endereço copiado", Toast.LENGTH_SHORT).show()
            }
        }
        iconControl(copyButton, "⧉", "Copiar endereço da rede")
        accessActions.addView(copyButton, LinearLayout.LayoutParams(dp(48), dp(44)))
        text(layout, "SERVIÇOS", 12f, muted, true).apply { setPadding(dp(3), dp(12), 0, 0) }
        addServiceCard(layout, "transmission", "Transmission", false)
        addServiceCard(layout, "dlna", "Servidor de mídia (DLNA)", false)
        addServiceCard(layout, "history", "Coletor de histórico", true)

        val preferences = section(layout, "")
        val bootPreferences = getSharedPreferences("homehub_settings", MODE_PRIVATE)
        bootSwitch = Switch(this).apply {
            text = "Iniciar servidor ao ligar o dispositivo"
            setTextColor(white)
            textSize = 14f
            setPadding(0, dp(4), 0, dp(4))
            thumbTintList = android.content.res.ColorStateList(arrayOf(intArrayOf(android.R.attr.state_checked), intArrayOf()), intArrayOf(green, muted))
            trackTintList = android.content.res.ColorStateList(arrayOf(intArrayOf(android.R.attr.state_checked), intArrayOf()), intArrayOf(Color.parseColor("#28584B"), Color.parseColor("#334155")))
            isEnabled = true
            isChecked = bootPreferences.getBoolean("boot_enabled", false)
            setOnCheckedChangeListener { _, checked ->
                bootPreferences.edit().putBoolean("boot_enabled", checked).apply()
            }
        }
        preferences.addView(bootSwitch)
        val storage = section(preferences, "")
        storage.setPadding(0, dp(5), 0, 0)
        val storageDetails = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; visibility = View.GONE }
        val storageToggle = control("Armazenamento e permissões  ›") {
            storageDetails.visibility = if (storageDetails.visibility == View.VISIBLE) View.GONE else View.VISIBLE
        }
        storage.addView(storageToggle)
        storage.addView(storageDetails)
        storage.addView(control("Permissões e funcionamento contínuo") { showGuide(false) },
            LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(8) })
        text(storageDetails, "Atenção! Arquivos armazenados na pasta exclusiva do aplicativo em cartões de memória, pendrives ou HDs externos podem ser apagados ao desinstalar o HomeHub. Faça backup antes de desinstalar.", 13f, muted)
        storageStatus = text(storageDetails,
            if (storageConfigured()) "Configuração inicial concluída." else "Armazenamento ainda não preparado.",
            13f, muted)
        storageAuthorizeButton = control("Autorizar armazenamento") { requestStorageAccess() }
        storagePrepareButton = control("Preparar pastas do HomeHub") { prepareStorage(false) }
        localImportButton = control("Copiar arquivo do HD") { pickLocalFile() }
        treeImportButton = control("Copiar pasta do HD") { pickLocalTree() }
        text(storageDetails, "Com o servidor parado, selecione o conteúdo original no HD. A cópia independente preserva os nomes e subpastas.", 13f, muted)
        importMeter = android.widget.ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = 100
            visibility = View.GONE
        }
        storageDetails.addView(importMeter, LinearLayout.LayoutParams(-1, dp(16)))
        cancelImport = control("Cancelar cópia") {
            cancelTree = true
            cancelImport.isEnabled = false
            storageStatus.text = "Cancelando cópia…"
        }
        cancelImport.visibility = View.GONE
        for (button in listOf(storageAuthorizeButton, storagePrepareButton, localImportButton, treeImportButton, cancelImport)) {
            storageDetails.addView(button, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(8) })
        }
        text(layout, "HomeHub · ${info.versionName}", 12f, muted).apply { gravity = Gravity.CENTER; setPadding(0, dp(12), 0, dp(8)) }

        screen.addView(layout)
        setContentView(screen)

        ViewCompat.setOnApplyWindowInsetsListener(screen) { v, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars()
            )

            v.setPadding(
                bars.left, bars.top,
                bars.right, bars.bottom
            )

            insets
        }

        if (
            Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) !=
                PackageManager.PERMISSION_GRANTED
        ) {
            requestPermissions(
                arrayOf(Manifest.permission.POST_NOTIFICATIONS),
                100
            )
        }

        renderState()
    }

    private fun storageConfigured(): Boolean =
        getSharedPreferences("homehub_settings", MODE_PRIVATE)
            .getBoolean("storage_setup_completed", false)

    @Suppress("DEPRECATION")
    private fun storageAuthorized(): Boolean = if (Build.VERSION.SDK_INT >= 30) {
        android.os.Environment.isExternalStorageManager()
    } else {
        (Build.VERSION.SDK_INT < 29 || android.os.Environment.isExternalStorageLegacy()) &&
            checkSelfPermission(Manifest.permission.READ_EXTERNAL_STORAGE) == PackageManager.PERMISSION_GRANTED &&
            checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) == PackageManager.PERMISSION_GRANTED
    }

    private fun homeSettings() = getSharedPreferences("homehub_settings", MODE_PRIVATE)

    private fun isMiuiDevice(): Boolean = listOf("xiaomi", "redmi", "poco").any {
        it.equals(Build.MANUFACTURER, true) || it.equals(Build.BRAND, true)
    }

    private fun miuiLockConfirmed(): Boolean =
        homeSettings().getBoolean("miui_recents_lock_confirmed", false)

    private fun refreshMiuiLockNotice() {
        miuiLockNotice?.visibility =
            if (isMiuiDevice() && !miuiLockConfirmed()) View.VISIBLE else View.GONE
    }

    private fun batteryExempt(): Boolean = try {
        getSystemService(android.os.PowerManager::class.java).isIgnoringBatteryOptimizations(packageName)
    } catch (error: Exception) { false }

    private fun notificationsAuthorized(): Boolean =
        (Build.VERSION.SDK_INT < 33 || checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED) &&
            getSystemService(android.app.NotificationManager::class.java).areNotificationsEnabled()

    private fun guideComplete(): Boolean = storageAuthorized() && notificationsAuthorized() && batteryExempt() &&
        (!isMiuiDevice() ||
            (homeSettings().getBoolean("miui_autostart_confirmed", false) &&
             homeSettings().getBoolean("miui_battery_confirmed", false) &&
             miuiLockConfirmed()))

    private fun appDetailsIntent() = Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
        Uri.parse("package:$packageName"))

    private fun openGuideSettings(vararg choices: Intent) {
        for (intent in choices) {
            try {
                startActivity(intent)
                return
            } catch (error: Exception) {
                android.util.Log.w("HomeHubSetup", "Settings screen unavailable", error)
            }
        }
        Toast.makeText(this, "Abra as configurações do aplicativo HomeHub no Android.", Toast.LENGTH_LONG).show()
    }

    private fun openBatterySettings() {
        openGuideSettings(Intent(android.provider.Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS), appDetailsIntent())
    }

    private fun openMiuiAutostart() {
        openGuideSettings(Intent().setClassName("com.miui.securitycenter",
            "com.miui.permcenter.autostart.AutoStartManagementActivity"), appDetailsIntent())
    }

    private fun openNotificationSettings() {
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 100)
        } else {
            openGuideSettings(Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, packageName), appDetailsIntent())
        }
    }

    private fun roundedDialog(content: LinearLayout): AlertDialog {
        val scroll = ScrollView(this).apply { addView(content); isFillViewport = false }
        val dialog = AlertDialog.Builder(this).setView(scroll).create()
        dialog.setOnShowListener {
            dialog.window?.setBackgroundDrawableResource(android.R.color.transparent)
            dialog.window?.setLayout((resources.displayMetrics.widthPixels - dp(32)).coerceAtMost(dp(440)), -2)
        }
        return dialog
    }

    private fun dialogContent(): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(20), dp(18), dp(20), dp(18))
        background = GradientDrawable().apply { setColor(Color.parseColor("#1C2739")); cornerRadius = dp(18).toFloat() }
    }

    private fun dialogButton(parent: LinearLayout, label: String, action: () -> Unit): Button {
        val b = control(label, action)
        parent.addView(b, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(8) })
        return b
    }

    private fun showGuide(startAfter: Boolean) {
        if (guideDialog?.isShowing == true || setupInProgress || isDestroyed || isFinishing) return
        val content = dialogContent()
        text(content, "Permissões e configurações", 20f, white, true)
        text(content, "Conceda as permissões e configure o início automático e a bateria para o funcionamento contínuo do HomeHub.", 14f, muted)
        val cards = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        content.addView(cards)
        val dialog = roundedDialog(content)
        guideDialog = dialog
        val refreshCards: () -> Unit = {
            cards.removeAllViews()
            fun item(title: String, ok: Boolean, detail: String, label: String, action: () -> Unit): LinearLayout {
                val row = section(cards, title)
                text(row, if (ok) "Concluído" else "Pendente", 12f, if (ok) green else Color.parseColor("#FBBF24"), true)
                text(row, detail, 12f, muted)
                if (!ok) dialogButton(row, label, action)
                return row
            }
            item("Armazenamento", storageAuthorized(), "Necessário para Torrents e Arquivos gerais.", "Autorizar armazenamento") { requestStorageAccess() }
            item("Notificações", notificationsAuthorized(), "Permita a notificação do servidor.", "Autorizar notificações") { openNotificationSettings() }
            item("Bateria (Android)", batteryExempt(), "Na lista de aplicativos, escolha HomeHub e desative a otimização se desejar manter o servidor ativo.", "Configurar bateria") { openBatterySettings() }
            item("Iniciar ao ligar o dispositivo", homeSettings().getBoolean("boot_enabled", false), "Opcional. Você pode desativar na tela inicial do aplicativo.", "Ativar início automático") {
                bootSwitch.isChecked = true
                guideRefresh?.invoke()
            }
            if (isMiuiDevice()) {
                val auto = homeSettings().getBoolean("miui_autostart_confirmed", false)
                val a = item("Início automático (MIUI)", auto, if (auto) "Confirmado por você; não verificável pelo Android." else "Ative o HomeHub na tela de início automático.", "Abrir início automático") { openMiuiAutostart() }
                dialogButton(a, if (auto) "Revisar confirmação" else "Já ativei na MIUI") {
                    homeSettings().edit().putBoolean("miui_autostart_confirmed", !auto).apply()
                    guideRefresh?.invoke()
                }
                val battery = homeSettings().getBoolean("miui_battery_confirmed", false)
                val b = item("Bateria (MIUI)", battery, if (battery) "Confirmado por você; não verificável pelo Android." else "Informações do app > Economia de bateria > Sem restrições.", "Abrir informações do app") { openGuideSettings(appDetailsIntent()) }
                dialogButton(b, if (battery) "Revisar confirmação" else "Já selecionei Sem restrições") {
                    homeSettings().edit().putBoolean("miui_battery_confirmed", !battery).apply()
                    guideRefresh?.invoke()
                }
                val lockCard = section(cards, "Cadeado nos aplicativos recentes")
                text(lockCard, if (miuiLockConfirmed()) "Confirmado por você" else "Proteção recomendada", 12f,
                    if (miuiLockConfirmed()) green else Color.parseColor("#FBBF24"), true)
                text(lockCard, "Abra os aplicativos recentes, pressione o cartão do HomeHub e selecione o cadeado, se disponível. Em algumas versões, a opção fica em Segurança > Acelerar > Configurações. O caminho varia conforme a versão do sistema.", 13f, muted)
                text(lockCard, "O Android não permite ao HomeHub verificar o cadeado. A confirmação é manual e pode ser desmarcada aqui.", 12f, muted)
                val lockCheck = android.widget.CheckBox(this).apply {
                    text = "Confirmo que ativei o cadeado."
                    setTextColor(white)
                    buttonTintList = android.content.res.ColorStateList.valueOf(blue)
                    isChecked = miuiLockConfirmed()
                    setOnCheckedChangeListener { _, checked ->
                        homeSettings().edit().putBoolean("miui_recents_lock_confirmed", checked).apply()
                        refreshMiuiLockNotice()
                        guideRefresh?.invoke()
                    }
                }
                lockCard.addView(lockCheck)
            }
        }
        guideRefresh = { refreshCards() }
        refreshCards()
        text(content, "Sem as configurações de bateria e início automático, o Android poderá interromper o servidor. O armazenamento é obrigatório; as outras opções podem ser configuradas depois.", 12f, Color.parseColor("#FBBF24"))
        dialogButton(content, "Verificar configurações") {
            guideRefresh?.invoke()
            Toast.makeText(this, if (guideComplete()) "Configuração concluída" else "Ainda há configurações pendentes", Toast.LENGTH_SHORT).show()
        }
        if (startAfter) dialogButton(content, "Iniciar servidor") {
            if (!storageAuthorized()) {
                Toast.makeText(this, "Autorize o armazenamento antes de iniciar.", Toast.LENGTH_LONG).show()
            } else {
                dialog.dismiss()
                sendAction(HomeHubService.ACTION_START, skipGuide = true)
            }
        }
        dialogButton(content, if (startAfter) "Agora não" else "Fechar") { dialog.dismiss() }
        dialog.setOnDismissListener { guideDialog = null; guideRefresh = null }
        dialog.show()
    }

    override fun onResume() {
        super.onResume()
        refreshMiuiLockNotice()
        guideRefresh?.invoke()
    }

    private fun showInitialStorage() {
        if (setupInProgress || pendingStorageStart || isFinishing || isDestroyed) return
        val content = dialogContent()
        text(content, "Configuração inicial", 20f, white, true)
        text(content, "Vamos preparar Torrents e AHS-Files e iniciar o servidor. O microSD é opcional. Arquivos existentes serão preservados. Atenção! Arquivos armazenados na pasta exclusiva do aplicativo em cartões de memória, pendrives ou HDs externos podem ser apagados ao desinstalar o HomeHub. Faça backup antes de desinstalar.", 14f, muted)
        val dialog = roundedDialog(content)
        dialogButton(content, "Configurar e iniciar") {
            dialog.dismiss()
            pendingStorageStart = true
            requestStorageAccess()
        }
        dialogButton(content, "Agora não") { dialog.dismiss() }
        dialog.show()
    }

    private fun afterStoragePermission() {
        guideRefresh?.invoke()
        val start = pendingStorageStart
        pendingStorageStart = false
        if (isDestroyed || isFinishing) return
        if (!storageAuthorized()) {
            storageStatus.text = "Armazenamento não autorizado."
            Toast.makeText(this, "Autorize o armazenamento para continuar.", Toast.LENGTH_LONG).show()
            renderState()
            return
        }
        if (start) prepareStorage(true)
        else {
            storageStatus.text = "Acesso autorizado. Prepare as pastas, se necessário."
            renderState()
        }
    }

    @Suppress("DEPRECATION")
    private fun requestStorageAccess() {
        if (setupInProgress) return
        if (storageAuthorized()) {
            afterStoragePermission()
            return
        }
        if (Build.VERSION.SDK_INT >= 30) {
            try {
                startActivityForResult(Intent(android.provider.Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                    Uri.parse("package:$packageName")), 131)
            } catch (error: Exception) {
                try {
                    startActivityForResult(Intent(android.provider.Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION), 131)
                } catch (ignored: Exception) {
                    afterStoragePermission()
                }
            }
        } else {
            requestPermissions(arrayOf(Manifest.permission.READ_EXTERNAL_STORAGE,
                Manifest.permission.WRITE_EXTERNAL_STORAGE), 130)
        }
    }

    @Suppress("DEPRECATION")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == 314 && resultCode == RESULT_OK) {
            try { data?.data?.let { confirmLocalTree(it) } }
            catch (_: Exception) { storageStatus.text = "Selecione uma subpasta de conteúdo no volume externo." }
        }
        if (requestCode == 313 && resultCode == RESULT_OK) {
            try { data?.data?.let { confirmLocalFile(it) } }
            catch (_: Exception) { storageStatus.text = "Seleção de arquivo inválida." }
        }
        if (requestCode == 131) afterStoragePermission()
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == 130) afterStoragePermission()
        if (requestCode == 100) guideRefresh?.invoke()
    }

    private fun prepareStorage(startAfter: Boolean) {
        if (setupInProgress || nativeWorking) return
        val phase = HomeHubService.phase
        val offline = phase == HomeHubService.Phase.STOPPED || phase == HomeHubService.Phase.ERROR
        if (!offline && phase != HomeHubService.Phase.RUNNING) return
        if (startAfter && !offline) return
        if (!storageAuthorized()) {
            pendingStorageStart = startAfter
            requestStorageAccess()
            return
        }
        setupInProgress = true
        storageStatus.text = "Preparando armazenamento…"
        renderState()
        val context = applicationContext
        Thread {
            val report = try {
                synchronized(Python::class.java) {
                    if (!Python.isStarted()) Python.start(AndroidPlatform(context))
                }
                JSONObject(Python.getInstance().getModule("homehub_web.filecore.runtime")
                    .callAttr("prepare_native", context, offline).toString())
            } catch (error: Exception) {
                android.util.Log.e("HomeHubStorage", "Preparation failed", error)
                JSONObject().put("internal_ready", false).put("external_failed", 0)
                    .put("message", "Não foi possível preparar o armazenamento. Tente novamente.")
            }
            runOnUiThread {
                if (!isDestroyed && !isFinishing) {
                    val ready = report.optBoolean("internal_ready", false)
                    val partial = report.optInt("external_failed", 0) > 0
                    val message = report.optString("message", "Preparação não confirmada.")
                    storageStatus.text = message
                    val content = dialogContent()
                    text(content, "Armazenamento", 20f, white, true)
                    text(content, message, 14f, muted)
                    val dialog = roundedDialog(content)
                    if (startAfter && ready) {
                        dialogButton(content, if (partial) "Iniciar com interno" else "Iniciar servidor") {
                            homeSettings().edit().putBoolean("storage_setup_completed", true).apply()
                            dialog.dismiss()
                            setupInProgress = false
                            sendAction(HomeHubService.ACTION_START, skipGuide = true)
                        }
                        dialogButton(content, "Agora não") { dialog.dismiss() }
                    } else {
                        dialogButton(content, "OK") { dialog.dismiss() }
                    }
                    dialog.setOnDismissListener {
                        setupInProgress = false
                        renderState()
                    }
                    dialog.show()
                } else {
                    setupInProgress = false
                }
            }
        }.start()
    }

    private fun dp(value: Int): Int {
        return (value * resources.displayMetrics.density).toInt()
    }

    private fun sendAction(action: String, skipGuide: Boolean = false) {

        if (setupInProgress || nativeWorking || pendingStorageStart) return

        if (
            action == HomeHubService.ACTION_START &&
            !adminConfigured()
        ) {
            showAdminSetup()
            return
        }

        if (action == HomeHubService.ACTION_START && !skipGuide && !guideComplete()) {
            showGuide(true)
            return
        }
        if (action == HomeHubService.ACTION_START && (!storageConfigured() || !storageAuthorized())) {
            showInitialStorage()
            return
        }
        startButton.isEnabled = false
        stopButton.isEnabled = false
        restartButton.isEnabled = false

        val intent = Intent(this, HomeHubService::class.java)
            .setAction(action)

        try {
            if (action == HomeHubService.ACTION_START && Build.VERSION.SDK_INT >= 26) {
                startForegroundService(intent)
            } else {
                startService(intent)
            }
        } catch (error: Exception) {
            android.widget.Toast.makeText(
                this,
                "Erro: $error",
                android.widget.Toast.LENGTH_LONG
            ).show()

            renderState()
        }
    }


    private fun adminConfigured(): Boolean {
        return File(
            filesDir,
            "homehub-beta/auth.json"
        ).isFile
    }

    private fun showAdminSetup() {

        val fields = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(24), dp(8), dp(24), dp(8))
        }

        val username = EditText(this).apply {
            hint = "Usuario"
            isSingleLine = true
            inputType = InputType.TYPE_CLASS_TEXT
        }

        fun passwordField(label: String): EditText {
            return EditText(this).apply {
                hint = label
                isSingleLine = true
                inputType =
                    InputType.TYPE_CLASS_TEXT or
                    InputType.TYPE_TEXT_VARIATION_PASSWORD
            }
        }

        val password = passwordField("Senha")
        val confirmation = passwordField("Confirmar senha")

        fields.addView(username)
        fields.addView(password)
        fields.addView(confirmation)

        val dialog = AlertDialog.Builder(this)
            .setTitle("Configurar administrador")
            .setMessage(
                "Crie suas credenciais de acesso ao dashboard."
            )
            .setView(fields)
            .setNegativeButton("Cancelar", null)
            .setPositiveButton("Criar administrador", null)
            .create()

        dialog.show()

        dialog.window?.addFlags(
            WindowManager.LayoutParams.FLAG_SECURE
        )

        dialog.getButton(
            AlertDialog.BUTTON_POSITIVE
        ).setOnClickListener {

            val user = username.text.toString().trim()
            val pass = password.text.toString()
            val confirm = confirmation.text.toString()

            if (!user.matches(
                    Regex("[a-zA-Z0-9_.-]{3,32}")
                )
            ) {
                username.error = "Usuario invalido"
                return@setOnClickListener
            }

            if (pass.length !in 6..128) {
                password.error = "Use de 6 a 128 caracteres"
                return@setOnClickListener
            }

            if (pass != confirm) {
                confirmation.error = "As senhas nao coincidem"
                return@setOnClickListener
            }

            password.text.clear()
            confirmation.text.clear()

            setupInProgress = true
            dialog.dismiss()
            renderState()

            val context = applicationContext

            Thread {

                var success = false

                try {
                    synchronized(Python::class.java) {
                        if (!Python.isStarted()) {
                            Python.start(
                                AndroidPlatform(context)
                            )
                        }
                    }

                    Python.getInstance()
                        .getModule("homehub_web.auth_service")
                        .callAttr("create_admin", user, pass)

                    success = true

                } catch (error: Exception) {
                    android.util.Log.e(
                        "HomeHubSetup",
                        "Administrator setup failed",
                        error
                    )
                }

                runOnUiThread {

                    setupInProgress = false

                    if (!isDestroyed && !isFinishing) {

                        val message = if (success) {
                            "Administrador criado. Inicie o servidor."
                        } else {
                            "Nao foi possivel criar o administrador."
                        }

                        Toast.makeText(
                            this,
                            message,
                            Toast.LENGTH_LONG
                        ).show()

                        renderState()
                    }
                }

            }.start()
        }
    }

    private fun localAddress(): String? {

        val manager = getSystemService(
            ConnectivityManager::class.java
        ) ?: return null

        val network = manager.activeNetwork ?: return null
        val properties = manager.getLinkProperties(network)

        return properties?.linkAddresses
            ?.map { it.address }
            ?.firstOrNull {
                it is Inet4Address && !it.isLoopbackAddress && !it.isAnyLocalAddress && !it.isLinkLocalAddress && !it.isMulticastAddress
            }
            ?.hostAddress
    }

    private fun text(parent: LinearLayout, value: String, size: Float, color: Int, bold: Boolean = false): TextView =
        TextView(this).apply {
            text = value
            textSize = size
            setTextColor(color)
            if (bold) setTypeface(null, android.graphics.Typeface.BOLD)
            setPadding(0, dp(2), 0, dp(2))
            parent.addView(this)
        }

    private fun section(parent: LinearLayout, title: String): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        background = GradientDrawable().apply {
            setColor(panel)
            cornerRadius = dp(12).toFloat()
        }
        setPadding(dp(12), dp(11), dp(12), dp(11))
        parent.addView(this, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(8) })
        if (title.isNotEmpty()) text(this, title, 16f, white, true)
    }

    private fun control(label: String, action: () -> Unit): Button = Button(this).apply {
        text = label
        isAllCaps = false
        textSize = 13f
        minHeight = dp(44)
        minimumHeight = dp(44)
        minWidth = 0
        minimumWidth = 0
        setPadding(dp(8), dp(4), dp(8), dp(4))
        val danger = label.startsWith("Parar") || label == "Pausar"
        val primary = label == "Abrir Dashboard" || label.startsWith("Iniciar") || label == "Retomar"
        val fill = if (danger) Color.parseColor("#43232C") else if (primary) Color.parseColor("#60A5FA") else Color.parseColor("#203B59")
        val fg = if (danger) Color.parseColor("#FCA5A5") else if (primary) Color.parseColor("#0D1522") else Color.parseColor("#BFDBFE")
        backgroundTintList = null
        val normal = GradientDrawable().apply { setColor(fill); cornerRadius = dp(8).toFloat() }
        val disabled = GradientDrawable().apply { setColor(Color.parseColor("#263448")); cornerRadius = dp(8).toFloat() }
        background = android.graphics.drawable.StateListDrawable().apply {
            addState(intArrayOf(-android.R.attr.state_enabled), disabled)
            addState(intArrayOf(), normal)
        }
        setTextColor(android.content.res.ColorStateList(arrayOf(intArrayOf(-android.R.attr.state_enabled), intArrayOf()), intArrayOf(muted, fg)))
        setOnClickListener { action() }
    }

    private fun openDashboard() {
        if (HomeHubService.phase != HomeHubService.Phase.RUNNING) return
        val host = localAddress() ?: "127.0.0.1"
        try {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("http://$host:18080/")))
        } catch (error: Exception) {
            Toast.makeText(this, "Nenhum navegador disponível", Toast.LENGTH_SHORT).show()
        }
    }

    private fun confirmMaster(action: String, message: String) {
        AlertDialog.Builder(this).setTitle("HomeHub").setMessage(message)
            .setNegativeButton("Cancelar", null).setPositiveButton("Confirmar") { _, _ ->
                if (HomeHubService.phase == HomeHubService.Phase.RUNNING) sendAction(action)
            }.show()
    }

    private fun iconControl(button: Button, symbol: String, description: String) {
        button.text = symbol
        button.contentDescription = description
        if (Build.VERSION.SDK_INT >= 26) button.tooltipText = description
        button.textSize = 19f
        button.setPadding(0, 0, 0, 0)
    }

    private fun addServiceCard(parent: LinearLayout, key: String, name: String, history: Boolean) {
        val card = section(parent, "")
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        card.addView(row)
        val symbol = when (key) { "transmission" -> "↓"; "dlna" -> "▷"; else -> "▥" }
        text(row, symbol, 21f, blue, true).apply { setPadding(0, 0, dp(10), 0) }
        val identity = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        row.addView(identity, LinearLayout.LayoutParams(0, -2, 1f))
        text(identity, name, 14f, white, true)
        val state = text(identity, "Indisponível", 12f, muted)
        val actions = if (history) listOf("start" to "Retomar", "stop" to "Pausar")
                      else listOf("start" to "Iniciar", "stop" to "Parar", "restart" to "Reiniciar")
        val buttons = mutableMapOf<String, Button>()
        for ((action, label) in actions) {
            val button = control(label) { confirmNative(key, action, name, label) }
            val glyph = when (action) { "start" -> "▶"; "restart" -> "↻"; else -> if (history) "Ⅱ" else "■" }
            iconControl(button, glyph, "$label $name")
            row.addView(button, LinearLayout.LayoutParams(dp(44), dp(44)).apply { marginStart = dp(5) })
            buttons[action] = button
        }
        if (history) text(card, "A manutenção e a proteção do microSD continuam ativas durante a pausa.", 11f, muted)
        serviceCards[key] = ServiceCard(state, buttons)
    }

    private fun confirmNative(key: String, action: String, name: String, label: String) {
        if (nativeBusy || nativeWorking || HomeHubService.phase != HomeHubService.Phase.RUNNING) return
        AlertDialog.Builder(this).setTitle(name).setMessage("$label este serviço?")
            .setNegativeButton("Cancelar", null).setPositiveButton("Confirmar") { _, _ ->
                if (nativeBusy || nativeWorking || HomeHubService.phase != HomeHubService.Phase.RUNNING) return@setPositiveButton
                nativeWorking = true
                renderState()
                Thread {
                    val message = try {
                        val data = JSONObject(Python.getInstance().getModule("homehub_probe")
                            .callAttr("native_controls_action", key, action).toString())
                        data.optString("message", "Operação não confirmada")
                    } catch (error: Exception) {
                        android.util.Log.e("HomeHubControls", "Service operation failed", error)
                        "Operação não confirmada. Consulte o status."
                    }
                    runOnUiThread {
                        nativeWorking = false
                        lastPoll = 0L
                        serviceStates.clear()
                        if (!isDestroyed && !isFinishing && visible) {
                            Toast.makeText(this, message, Toast.LENGTH_LONG).show()
                            renderState()
                        }
                    }
                }.start()
            }.show()
    }

    private fun qrBitmap(matrix: JSONArray): Bitmap {
        val n = matrix.length()
        require(n in 21..185)
        val scale = 6
        val width = n * scale
        val pixels = IntArray(width * width) { Color.WHITE }
        for (y in 0 until n) {
            val row = matrix.getJSONArray(y)
            require(row.length() == n)
            for (x in 0 until n) if (row.getBoolean(x)) {
                for (dy in 0 until scale) {
                    val from = (y * scale + dy) * width + x * scale
                    java.util.Arrays.fill(pixels, from, from + scale, Color.BLACK)
                }
            }
        }
        return Bitmap.createBitmap(pixels, width, width, Bitmap.Config.ARGB_8888)
    }

    private fun pollNative(ip: String?) {
        if (nativeBusy || nativeWorking || !visible || !Python.isStarted()) return
        nativeBusy = true
        lastPoll = SystemClock.elapsedRealtime()
        val needQr = ip != null && qrAddress != ip
        Thread {
            var data: JSONObject? = null
            var bitmap: Bitmap? = null
            try {
                val module = Python.getInstance().getModule("homehub_probe")
                data = JSONObject(module.callAttr("native_controls_status").toString())
                if (needQr) bitmap = qrBitmap(JSONArray(module.callAttr("native_dashboard_qr", ip).toString()))
            } catch (error: Exception) {
                android.util.Log.w("HomeHubControls", "Status or QR unavailable", error)
            }
            runOnUiThread {
                nativeBusy = false
                if (!isDestroyed && !isFinishing && visible && HomeHubService.phase == HomeHubService.Phase.RUNNING) {
                    for (key in serviceCards.keys) serviceStates[key] = data?.optString(key, "unknown") ?: "unknown"
                    if (bitmap != null && ip == localAddress()) {
                        qrAddress = ip
                        qrView.setImageBitmap(bitmap)
                    }
                    renderState()
                }
            }
        }.start()
    }

    private fun renderState() {
        val phase = HomeHubService.phase
        val running = phase == HomeHubService.Phase.RUNNING
        if (lastPhase != phase) {
            serviceStates.clear()
            lastPoll = 0L
            lastPhase = phase
        }
        val busy = nativeWorking || setupInProgress || pendingStorageStart
        val storageIdle = !busy && (running || phase == HomeHubService.Phase.STOPPED || phase == HomeHubService.Phase.ERROR)
        localImportButton.isEnabled = !busy && phase == HomeHubService.Phase.STOPPED
        treeImportButton.isEnabled = localImportButton.isEnabled
        storageAuthorizeButton.isEnabled = storageIdle
        storagePrepareButton.isEnabled = storageIdle
        startButton.text = if (adminConfigured()) "Iniciar servidor" else "Configurar administrador"
        startButton.isEnabled = !busy && (phase == HomeHubService.Phase.STOPPED || phase == HomeHubService.Phase.ERROR)
        stopButton.isEnabled = running && !busy
        restartButton.isEnabled = running && !busy
        startButton.visibility = if (running) View.GONE else View.VISIBLE
        stopButton.visibility = if (running) View.VISIBLE else View.GONE
        restartButton.visibility = if (running) View.VISIBLE else View.GONE
        dashboardButton.isEnabled = running
        addressView.isClickable = running
        val ip = if (running) localAddress() else null
        copyButton.isEnabled = ip != null
        addressView.text = when {
            !running -> "Servidor indisponível"
            ip == null -> "Rede LAN indisponível. Acesso local disponível."
            else -> "http://$ip:18080/"
        }
        if (ip == null || qrAddress != ip) {
            qrAddress = null
            qrView.setImageDrawable(null)
            qrView.visibility = View.GONE
        } else qrView.visibility = View.VISIBLE
        qrHint.text = when {
            !running -> "Inicie o servidor para acessar."
            ip == null -> "Conecte à rede local para gerar o QR Code."
            qrAddress == ip -> "Escaneie com outro dispositivo da rede local."
            else -> "Preparando QR Code…"
        }
        val phaseLabel = when (phase) {
            HomeHubService.Phase.RUNNING -> "Em execução"
            HomeHubService.Phase.STOPPED -> "Parado"
            HomeHubService.Phase.STARTING -> "Iniciando…"
            HomeHubService.Phase.STOPPING -> "Encerrando…"
            HomeHubService.Phase.RESTARTING -> "Reiniciando…"
            HomeHubService.Phase.ERROR -> "Erro: ${HomeHubService.status}"
        }
        masterTitle.text = if (running) "● Servidor em execução" else "Servidor: $phaseLabel"
        masterTitle.setTextColor(if (phase == HomeHubService.Phase.ERROR) Color.parseColor("#F87171") else if (running) green else white)
        (masterPanel.background as? GradientDrawable)?.setColor(if (running) Color.parseColor("#152A29") else panel)
        val activeServices = if (running) 1 + serviceCards.keys.count { serviceStates[it] == "running" } else 0
        statusView.setTextColor(muted)
        statusView.text = "${activeServices} serviço(s) ativo(s) · Wake Lock: ${if (HomeHubService.wakeLockHeld) "Ativo" else "Inativo"}"
        for ((key, card) in serviceCards) {
            val state = if (running) serviceStates[key] ?: "unknown" else "offline"
            card.status.text = when (state) {
                "running" -> "Em execução"
                "stopped" -> "Parado"
                "paused" -> "Coleta pausada"
                "offline" -> "Servidor indisponível"
                else -> "Verificando / estado desconhecido"
            }
            card.status.setTextColor(if (state == "running") green else muted)
            for ((action, button) in card.buttons) {
                button.visibility = if (state == "offline" || state == "unknown" || (state == "running" && action == "start") || ((state == "stopped" || state == "paused") && action != "start")) View.GONE else View.VISIBLE
                button.isEnabled = running && !busy && !nativeBusy && when (action) {
                    "start" -> state == "stopped" || state == "paused"
                    "stop", "restart" -> state == "running"
                    else -> false
                }
            }
        }
        if (running && (lastPoll == 0L || SystemClock.elapsedRealtime() - lastPoll >= 5000L)) pollNative(ip)
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putBoolean("pending_storage_start", pendingStorageStart)
        super.onSaveInstanceState(outState)
    }

    override fun onStart() {
        super.onStart()
        visible = true
        lastPoll = 0L
        handler.removeCallbacks(refresh)
        handler.post(refresh)
    }

    override fun onStop() {
        visible = false
        handler.removeCallbacks(refresh)
        super.onStop()
    }
}
