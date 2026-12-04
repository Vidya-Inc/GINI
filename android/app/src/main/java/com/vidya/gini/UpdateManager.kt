package com.vidya.gini

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.util.concurrent.atomic.AtomicBoolean

object UpdateManager {
    private val SEMVER_REGEX = Regex("""^v?(\d+)\.(\d+)\.(\d+)$""")
    private val SHA_LINE_REGEX = Regex("""^([a-fA-F0-9]{64})\s+\*?(.+)$""")

    data class ReleaseAsset(
        val name: String,
        val url: String,
        val size: Long,
        val sha256: String,
    )

    data class UpdateCheckResult(
        val status: String,
        val currentVersion: String,
        val latestVersion: String,
        val updateAvailable: Boolean,
        val releaseName: String,
        val releaseNotes: String,
        val htmlUrl: String,
        val apkAsset: ReleaseAsset?,
        val error: String = "",
    )

    fun parseSemVer(raw: String?): Triple<Int, Int, Int>? {
        val m = SEMVER_REGEX.matchEntire(raw?.trim().orEmpty()) ?: return null
        return Triple(m.groupValues[1].toInt(), m.groupValues[2].toInt(), m.groupValues[3].toInt())
    }

    fun isNewerVersion(current: String, latest: String): Boolean {
        val c = parseSemVer(current) ?: return false
        val l = parseSemVer(latest) ?: return false
        if (l.first != c.first) return l.first > c.first
        if (l.second != c.second) return l.second > c.second
        return l.third > c.third
    }

    fun parseChecksums(raw: String): Map<String, String> {
        val out = mutableMapOf<String, String>()
        for (line in raw.lineSequence()) {
            val clean = line.trim()
            if (clean.isEmpty() || clean.startsWith("#")) continue
            val m = SHA_LINE_REGEX.matchEntire(clean) ?: continue
            val hex = m.groupValues[1].lowercase()
            val fileName = m.groupValues[2].trim().substringAfterLast('/')
            out[fileName] = hex
        }
        return out
    }

    fun sha256Hex(file: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buf = ByteArray(16 * 1024)
            while (true) {
                val read = input.read(buf)
                if (read <= 0) break
                md.update(buf, 0, read)
            }
        }
        return md.digest().joinToString("") { "%02x".format(it) }
    }

    fun verifyFileSha256(file: File, expectedHex: String): Boolean {
        val cleanExpected = expectedHex.trim().lowercase()
        if (!cleanExpected.matches(Regex("^[a-f0-9]{64}$"))) return false
        if (!file.isFile) return false
        val actual = sha256Hex(file).lowercase()
        return MessageDigest.isEqual(actual.toByteArray(), cleanExpected.toByteArray())
    }

    fun checkLatestRelease(
        githubRepo: String = BuildConfig.GINI_GITHUB_REPO,
        currentVersion: String = BuildConfig.GINI_VERSION_NAME,
    ): UpdateCheckResult {
        val releasesPage = "https://github.com/$githubRepo/releases"
        val apiUrl = "https://api.github.com/repos/$githubRepo/releases/latest"
        return try {
            val conn = (URL(apiUrl).openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 10_000
                readTimeout = 10_000
                setRequestProperty("Accept", "application/vnd.github+json")
                setRequestProperty("User-Agent", "GINI-Android/$currentVersion")
            }
            val code = conn.responseCode
            if (code == 404) {
                return UpdateCheckResult(
                    status = "no_release",
                    currentVersion = currentVersion,
                    latestVersion = currentVersion,
                    updateAvailable = false,
                    releaseName = "",
                    releaseNotes = "",
                    htmlUrl = releasesPage,
                    apkAsset = null,
                    error = "No published release found yet.",
                )
            }
            if (code == 403 || code == 429) {
                return UpdateCheckResult(
                    status = "rate_limited",
                    currentVersion = currentVersion,
                    latestVersion = currentVersion,
                    updateAvailable = false,
                    releaseName = "",
                    releaseNotes = "",
                    htmlUrl = releasesPage,
                    apkAsset = null,
                    error = "GitHub API rate limit reached. Try again later.",
                )
            }
            if (code !in 200..299) {
                return UpdateCheckResult(
                    status = "error",
                    currentVersion = currentVersion,
                    latestVersion = currentVersion,
                    updateAvailable = false,
                    releaseName = "",
                    releaseNotes = "",
                    htmlUrl = releasesPage,
                    apkAsset = null,
                    error = "GitHub API error (HTTP $code).",
                )
            }

            val body = conn.inputStream.bufferedReader().use { it.readText() }
            val json = JSONObject(body)
            if (json.optBoolean("draft") || json.optBoolean("prerelease")) {
                return UpdateCheckResult(
                    status = "no_release",
                    currentVersion = currentVersion,
                    latestVersion = currentVersion,
                    updateAvailable = false,
                    releaseName = "",
                    releaseNotes = "",
                    htmlUrl = releasesPage,
                    apkAsset = null,
                    error = "Latest release is not a stable production build.",
                )
            }

            val tag = json.optString("tag_name").trim()
            val parsedLatest = parseSemVer(tag)
                ?: return UpdateCheckResult(
                    status = "no_release",
                    currentVersion = currentVersion,
                    latestVersion = currentVersion,
                    updateAvailable = false,
                    releaseName = "",
                    releaseNotes = "",
                    htmlUrl = releasesPage,
                    apkAsset = null,
                    error = "Unsupported version tag: $tag",
                )
            val latestStr = "${parsedLatest.first}.${parsedLatest.second}.${parsedLatest.third}"
            val assetsArr = json.optJSONArray("assets")

            var checksumsUrl: String? = null
            var rawApkName = ""
            var rawApkUrl = ""
            var rawApkSize = 0L

            if (assetsArr != null) {
                for (i in 0 until assetsArr.length()) {
                    val item = assetsArr.optJSONObject(i) ?: continue
                    val name = item.optString("name")
                    val dlUrl = item.optString("browser_download_url")
                    if (!dlUrl.startsWith("https://")) continue
                    val low = name.lowercase()
                    if (low == "sha256sums.txt" || low == "checksums.txt") {
                        checksumsUrl = dlUrl
                    } else if (low.endsWith(".apk") && (rawApkUrl.isEmpty() || "android" in low)) {
                        rawApkName = name
                        rawApkUrl = dlUrl
                        rawApkSize = item.optLong("size", 0L)
                    }
                }
            }

            val sumsMap = if (checksumsUrl != null) {
                runCatching { fetchSmallText(checksumsUrl) }.getOrNull()?.let(::parseChecksums) ?: emptyMap()
            } else {
                emptyMap()
            }

            val apkAsset = if (rawApkUrl.isNotEmpty()) {
                ReleaseAsset(
                    name = rawApkName,
                    url = rawApkUrl,
                    size = rawApkSize,
                    sha256 = sumsMap[rawApkName].orEmpty(),
                )
            } else {
                null
            }

            val newer = isNewerVersion(currentVersion, latestStr)
            UpdateCheckResult(
                status = if (newer) "update_available" else "up_to_date",
                currentVersion = currentVersion,
                latestVersion = latestStr,
                updateAvailable = newer,
                releaseName = json.optString("name", "GINI v$latestStr"),
                releaseNotes = json.optString("body", "").trim(),
                htmlUrl = json.optString("html_url", releasesPage),
                apkAsset = apkAsset,
            )
        } catch (e: Exception) {
            UpdateCheckResult(
                status = "offline",
                currentVersion = currentVersion,
                latestVersion = currentVersion,
                updateAvailable = false,
                releaseName = "",
                releaseNotes = "",
                htmlUrl = releasesPage,
                apkAsset = null,
                error = "No internet connection or GitHub unreachable.",
            )
        }
    }

    private fun fetchSmallText(urlStr: String): String {
        val conn = (URL(urlStr).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 8_000
            readTimeout = 8_000
            setRequestProperty("User-Agent", "GINI-Android/${BuildConfig.GINI_VERSION_NAME}")
        }
        if (conn.responseCode !in 200..299) return ""
        return conn.inputStream.bufferedReader().use { it.readText().take(65_536) }
    }

    fun downloadAndVerifyApk(
        context: Context,
        asset: ReleaseAsset,
        cancelFlag: AtomicBoolean,
        onProgress: (Int, Long, Long) -> Unit,
    ): Result<File> {
        if (!asset.url.startsWith("https://")) {
            return Result.failure(SecurityException("Only HTTPS downloads are allowed."))
        }
        if (asset.sha256.isBlank()) {
            return Result.failure(SecurityException("Missing SHA-256 checksum for ${asset.name}. Refusing unverified install."))
        }

        val updatesDir = File(context.cacheDir, "updates").apply { mkdirs() }
        updatesDir.listFiles()?.forEach { old -> old.delete() }

        val targetFile = File(updatesDir, asset.name)
        val tmpFile = File(updatesDir, "${asset.name}.part")

        return try {
            val conn = (URL(asset.url).openConnection() as HttpURLConnection).apply {
                instanceFollowRedirects = true
                connectTimeout = 15_000
                readTimeout = 30_000
                setRequestProperty("User-Agent", "GINI-Android/${BuildConfig.GINI_VERSION_NAME}")
            }
            if (conn.responseCode !in 200..299) {
                return Result.failure(IllegalStateException("Download failed (HTTP ${conn.responseCode})."))
            }
            val total = if (conn.contentLengthLong > 0) conn.contentLengthLong else asset.size
            var downloaded = 0L

            conn.inputStream.use { input ->
                FileOutputStream(tmpFile).use { output ->
                    val buf = ByteArray(16 * 1024)
                    while (true) {
                        if (cancelFlag.get()) {
                            tmpFile.delete()
                            return Result.failure(IllegalStateException("Download cancelled."))
                        }
                        val read = input.read(buf)
                        if (read == -1) break
                        output.write(buf, 0, read)
                        downloaded += read
                        val pct = if (total > 0) ((downloaded * 100) / total).toInt().coerceIn(0, 100) else 0
                        onProgress(pct, downloaded, total)
                    }
                    output.flush()
                }
            }

            if (!verifyFileSha256(tmpFile, asset.sha256)) {
                tmpFile.delete()
                return Result.failure(SecurityException("SHA-256 checksum mismatch. Downloaded APK was deleted."))
            }

            if (targetFile.exists()) targetFile.delete()
            if (!tmpFile.renameTo(targetFile)) {
                tmpFile.copyTo(targetFile, overwrite = true)
                tmpFile.delete()
            }
            Result.success(targetFile)
        } catch (e: Exception) {
            tmpFile.delete()
            Result.failure(e)
        }
    }

    fun canInstallPackages(context: Context): Boolean {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            context.packageManager.canRequestPackageInstalls()
        } else {
            true
        }
    }

    fun buildUnknownSourcesSettingsIntent(context: Context): Intent {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Intent(
                Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                Uri.parse("package:${context.packageName}"),
            ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        } else {
            Intent(Settings.ACTION_SECURITY_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
    }

    fun buildInstallIntent(context: Context, apkFile: File): Intent {
        val uri = FileProvider.getUriForFile(
            context,
            "${context.packageName}.fileprovider",
            apkFile,
        )
        return Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "application/vnd.android.package-archive")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
    }
}
