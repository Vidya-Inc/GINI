package com.vidya.gini

import android.annotation.SuppressLint
import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.view.Gravity
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.activity.addCallback
import androidx.appcompat.app.AppCompatActivity
import androidx.browser.customtabs.CustomTabsIntent
import org.json.JSONObject
import java.io.File
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

class MainActivity : AppCompatActivity() {

    private lateinit var webView: WebView
    private lateinit var offlineContainer: LinearLayout
    private lateinit var offlineMessage: TextView

    private val executor = Executors.newSingleThreadExecutor()
    private val cancelDownload = AtomicBoolean(false)

    @Volatile
    private var latestCheckResult: UpdateManager.UpdateCheckResult? = null

    @Volatile
    private var verifiedApkFile: File? = null

    private fun prefs() = getSharedPreferences("gini_prefs", Context.MODE_PRIVATE)

    private fun savedServerUrl(): String =
        prefs().getString("server_url", "")?.trim().orEmpty()

    private fun saveServerUrl(url: String) {
        prefs().edit().putString("server_url", url.trim().trimEnd('/')).apply()
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val root = FrameLayout(this)

        webView = WebView(this).apply {
            layoutParams = FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT,
            )
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.databaseEnabled = true
            settings.setSupportZoom(false)
            CookieManager.getInstance().setAcceptCookie(true)
            CookieManager.getInstance().setAcceptThirdPartyCookies(this, true)
            addJavascriptInterface(AndroidBridge(), "GiniAndroid")
            webChromeClient = WebChromeClient()
            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(
                    view: WebView?,
                    request: WebResourceRequest?,
                ): Boolean {
                    val uri = request?.url ?: return false
                    val host = uri.host?.lowercase().orEmpty()
                    // Google blocks embedded WebViews; open OAuth & GitHub releases safely in Custom Tabs.
                    if (host == "accounts.google.com" || host == "github.com") {
                        CustomTabsIntent.Builder().build().launchUrl(this@MainActivity, uri)
                        return true
                    }
                    return false
                }

                override fun onPageFinished(view: WebView?, url: String?) {
                    super.onPageFinished(view, url)
                    CookieManager.getInstance().flush()
                }

                override fun onReceivedError(
                    view: WebView?,
                    request: WebResourceRequest?,
                    error: WebResourceError?,
                ) {
                    if (request?.isForMainFrame == true) {
                        showOfflineFallback("Cannot reach GINI backend (${error?.description ?: "offline"}).")
                    }
                }
            }
        }

        offlineContainer = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(48, 48, 48, 48)
            setBackgroundColor(0xFFFFFFFF.toInt())
            visibility = FrameLayout.GONE

            addView(TextView(this@MainActivity).apply {
                text = "GINI v${BuildConfig.GINI_VERSION_NAME}"
                textSize = 22f
                setTextColor(0xFF0A0A0A.toInt())
                gravity = Gravity.CENTER
            })
            offlineMessage = TextView(this@MainActivity).apply {
                text = "Configure your GINI server URL (HTTPS tunnel or local PC server) to begin."
                textSize = 14f
                setTextColor(0xFF525252.toInt())
                gravity = Gravity.CENTER
                setPadding(0, 20, 0, 32)
            }
            addView(offlineMessage)

            addView(Button(this@MainActivity).apply {
                text = "Set Server URL"
                setOnClickListener { promptForServerUrl() }
            })
            addView(Button(this@MainActivity).apply {
                text = "Retry Connection"
                setOnClickListener { loadConfiguredServer() }
            })
            addView(Button(this@MainActivity).apply {
                text = "Check App Updates"
                setOnClickListener { checkForUpdatesWithDialog() }
            })
        }

        root.addView(webView)
        root.addView(offlineContainer)
        setContentView(root)

        onBackPressedDispatcher.addCallback(this) {
            if (webView.canGoBack()) {
                webView.goBack()
            } else {
                finish()
            }
        }

        if (!handleAuthRedirectIntent(intent)) {
            loadConfiguredServer()
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleAuthRedirectIntent(intent)
    }

    private fun handleAuthRedirectIntent(intent: Intent?): Boolean {
        val data = intent?.data ?: return false
        if (data.scheme != "gini" || data.host != "auth") return false
        val otc = data.getQueryParameter("otc")?.trim().orEmpty()
        val baseUrl = savedServerUrl()
        if (otc.isEmpty() || baseUrl.isEmpty()) return false
        offlineContainer.visibility = FrameLayout.GONE
        webView.visibility = FrameLayout.VISIBLE
        webView.loadUrl("$baseUrl/api/auth/mobile-complete?otc=${Uri.encode(otc)}")
        return true
    }

    private fun loadConfiguredServer() {
        val url = savedServerUrl()
        if (url.isEmpty()) {
            showOfflineFallback("No GINI server URL set yet. Enter your GINI HTTPS URL or local network server URL.")
            return
        }
        offlineContainer.visibility = FrameLayout.GONE
        webView.visibility = FrameLayout.VISIBLE
        webView.loadUrl(url)
    }

    private fun showOfflineFallback(message: String) {
        runOnUiThread {
            offlineMessage.text = message
            webView.visibility = FrameLayout.GONE
            offlineContainer.visibility = FrameLayout.VISIBLE
        }
    }

    private fun promptForServerUrl() {
        val input = EditText(this).apply {
            hint = "https://your-gini-url.ngrok-free.app"
            setText(savedServerUrl())
        }
        AlertDialog.Builder(this)
            .setTitle("GINI Server Endpoint")
            .setMessage("Enter the URL where your GINI backend is running. Saved separately from app updates.")
            .setView(input)
            .setPositiveButton("Connect") { _, _ ->
                val entered = input.text.toString().trim()
                if (entered.startsWith("https://") || entered.startsWith("http://127.0.0.1") || entered.startsWith("http://localhost") || entered.startsWith("http://10.0.2.2")) {
                    saveServerUrl(entered)
                    loadConfiguredServer()
                } else {
                    showOfflineFallback("Use HTTPS for remote servers (or localhost / 10.0.2.2 for local testing).")
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun emitStateToWeb(patch: Map<String, Any?>) {
        val obj = JSONObject(patch)
        runOnUiThread {
            val js = "window.dispatchEvent(new CustomEvent('gini-android-updater', { detail: $obj }));"
            webView.evaluateJavascript(js, null)
        }
    }

    private fun checkForUpdatesWithDialog() {
        executor.execute {
            val res = UpdateManager.checkLatestRelease()
            latestCheckResult = res
            runOnUiThread {
                if (res.updateAvailable && res.apkAsset != null) {
                    AlertDialog.Builder(this)
                        .setTitle("Update available: v${res.latestVersion}")
                        .setMessage(res.releaseNotes.ifBlank { "A new version of GINI is ready to download." })
                        .setPositiveButton("Download & Verify") { _, _ -> startApkDownload(res.apkAsset) }
                        .setNegativeButton("Later", null)
                        .show()
                } else {
                    AlertDialog.Builder(this)
                        .setTitle(if (res.status == "up_to_date") "GINI is up to date" else "Update Check")
                        .setMessage(res.error.ifBlank { "Installed version v${res.currentVersion} is the latest stable release." })
                        .setPositiveButton("OK", null)
                        .show()
                }
            }
        }
    }

    private fun startApkDownload(asset: UpdateManager.ReleaseAsset) {
        cancelDownload.set(false)
        emitStateToWeb(mapOf("status" to "downloading", "progress" to 0, "latestVersion" to (latestCheckResult?.latestVersion ?: "")))
        executor.execute {
            val result = UpdateManager.downloadAndVerifyApk(this, asset, cancelDownload) { pct, bytes, total ->
                emitStateToWeb(
                    mapOf(
                        "status" to "downloading",
                        "progress" to pct,
                        "transferredBytes" to bytes,
                        "totalBytes" to total,
                    ),
                )
            }
            result.onSuccess { file ->
                verifiedApkFile = file
                emitStateToWeb(mapOf("status" to "ready_to_install", "progress" to 100))
                runOnUiThread { triggerInstallVerifiedApk() }
            }.onFailure { err ->
                emitStateToWeb(mapOf("status" to "error", "error" to (err.message ?: "Download failed.")))
            }
        }
    }

    private fun triggerInstallVerifiedApk() {
        val file = verifiedApkFile ?: return
        if (!UpdateManager.canInstallPackages(this)) {
            emitStateToWeb(mapOf("status" to "ready_to_install", "needsPermission" to true))
            AlertDialog.Builder(this)
                .setTitle("Allow app installation")
                .setMessage("Android requires permission for GINI to launch the verified APK installer.")
                .setPositiveButton("Open Settings") { _, _ ->
                    startActivity(UpdateManager.buildUnknownSourcesSettingsIntent(this))
                }
                .setNegativeButton("Cancel", null)
                .show()
            return
        }
        startActivity(UpdateManager.buildInstallIntent(this, file))
    }

    inner class AndroidBridge {
        @JavascriptInterface
        fun getVersionInfo(): String {
            return JSONObject(
                mapOf(
                    "platform" to "android",
                    "version" to BuildConfig.GINI_VERSION_NAME,
                    "versionCode" to BuildConfig.GINI_VERSION_CODE,
                    "githubRepo" to BuildConfig.GINI_GITHUB_REPO,
                    "canInstallPackages" to UpdateManager.canInstallPackages(this@MainActivity),
                ),
            ).toString()
        }

        @JavascriptInterface
        fun checkForUpdates() {
            emitStateToWeb(mapOf("status" to "checking", "error" to ""))
            executor.execute {
                val res = UpdateManager.checkLatestRelease()
                latestCheckResult = res
                emitStateToWeb(
                    mapOf(
                        "platform" to "android",
                        "status" to res.status,
                        "currentVersion" to res.currentVersion,
                        "latestVersion" to res.latestVersion,
                        "updateAvailable" to res.updateAvailable,
                        "releaseNotes" to res.releaseNotes,
                        "htmlUrl" to res.htmlUrl,
                        "error" to res.error,
                    ),
                )
            }
        }

        @JavascriptInterface
        fun downloadUpdate() {
            val asset = latestCheckResult?.apkAsset
            if (asset == null) {
                emitStateToWeb(mapOf("status" to "error", "error" to "No Android APK asset found in latest release."))
                return
            }
            startApkDownload(asset)
        }

        @JavascriptInterface
        fun installUpdate() {
            runOnUiThread { triggerInstallVerifiedApk() }
        }

        @JavascriptInterface
        fun configureServer() {
            runOnUiThread { promptForServerUrl() }
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        executor.shutdownNow()
    }
}
