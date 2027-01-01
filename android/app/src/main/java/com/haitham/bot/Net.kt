package com.haitham.bot

import android.content.Context
import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener
import java.io.IOException
import java.security.KeyStore
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.concurrent.TimeUnit
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import javax.net.ssl.SSLContext
import javax.net.ssl.X509TrustManager

/** What the phone needs to reach the user's own server. */
data class Server(val host: String, val port: Int, val fingerprint: String, val token: String) {
    val url get() = "https://$host:$port"
}

data class PairCode(val host: String, val port: Int, val fingerprint: String, val code: String) {
    companion object {
        /** Accepts the HB1.… text printed by the server, ignoring spaces or line breaks added by copying. */
        fun parse(text: String): PairCode? = runCatching {
            val raw = text.filterNot { it.isWhitespace() }.substringAfter("HB1.", "")
            val j = JSONObject(String(java.util.Base64.getUrlDecoder().decode(raw)))
            PairCode(j.getString("h"), j.getInt("p"), j.getString("f").lowercase(), j.getString("c"))
                .takeIf { it.fingerprint.length == 64 && it.port in 1..65535 && it.host.isNotBlank() }
        }.getOrNull()
    }
}

/** The pairing token is encrypted with a key that never leaves the phone's secure hardware. */
class Vault(ctx: Context) {
    private val prefs = ctx.getSharedPreferences("bot", Context.MODE_PRIVATE)

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getKey("bot", null) as? SecretKey)?.let { return it }
        val spec = KeyGenParameterSpec.Builder("bot", KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build()
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").run { init(spec); generateKey() }
    }

    fun save(s: Server) {
        val c = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, key()) }
        val plain = JSONObject(mapOf("h" to s.host, "p" to s.port, "f" to s.fingerprint, "t" to s.token)).toString().toByteArray()
        prefs.edit().putString("server", Base64.encodeToString(c.iv + c.doFinal(plain), Base64.NO_WRAP)).apply()
    }

    fun load(): Server? = runCatching {
        val b = Base64.decode(prefs.getString("server", null) ?: return null, Base64.NO_WRAP)
        val c = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, b, 0, 12)) }
        val j = JSONObject(String(c.doFinal(b, 12, b.size - 12)))
        Server(j.getString("h"), j.getInt("p"), j.getString("f"), j.getString("t"))
    }.getOrNull()

    fun clear() = prefs.edit().remove("server").remove("lastEvent").apply()

    /** True when the trading engine runs on this phone instead of a server. */
    var local: Boolean
        get() = prefs.getBoolean("local", false)
        set(v) = prefs.edit().putBoolean("local", v).apply()
    var arabic: Boolean
        get() = prefs.getBoolean("ar", true)
        set(v) = prefs.edit().putBoolean("ar", v).apply()
    var lock: Boolean
        get() = prefs.getBoolean("lock", true)
        set(v) = prefs.edit().putBoolean("lock", v).apply()
    var alerts: Boolean
        get() = prefs.getBoolean("alerts", false)
        set(v) = prefs.edit().putBoolean("alerts", v).apply()
    var lastEvent: Long
        get() = prefs.getLong("lastEvent", 0)
        set(v) = prefs.edit().putLong("lastEvent", v).apply()
}

/** Trusts exactly one certificate: the one whose fingerprint came with the pairing text. */
class PinnedTrust(private val fingerprint: String) : X509TrustManager {
    override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
        val fp = MessageDigest.getInstance("SHA-256").digest(chain[0].encoded).joinToString("") { "%02x".format(it) }
        if (!MessageDigest.isEqual(fp.toByteArray(), fingerprint.toByteArray())) throw CertificateException("Server identity does not match")
    }

    override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) = throw CertificateException("not used")
    override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
}

class ApiError(val status: Int, val ar: String, val en: String) : IOException(en)

class Api(private val base: String, fingerprint: String, private val token: String?) {
    val http: OkHttpClient = run {
        val tm = PinnedTrust(fingerprint)
        val ssl = SSLContext.getInstance("TLS").apply { init(null, arrayOf(tm), SecureRandom()) }
        OkHttpClient.Builder().sslSocketFactory(ssl.socketFactory, tm)
            .hostnameVerifier { _, _ -> true }   // identity is proven by the pinned fingerprint, not by a domain name
            .followRedirects(false)
            .connectTimeout(12, TimeUnit.SECONDS).readTimeout(90, TimeUnit.SECONDS).pingInterval(25, TimeUnit.SECONDS).build()
    }

    fun request(path: String): Request.Builder =
        Request.Builder().url(base + path).apply { token?.let { header("Authorization", "Bearer $it") } }

    suspend fun call(method: String, path: String, body: JSONObject? = null): Any = withContext(Dispatchers.IO) {
        val rb = if (method == "GET") null else (body ?: JSONObject()).toString().toRequestBody("application/json".toMediaType())
        val res = try {
            http.newCall(request(path).method(method, rb).build()).execute()
        } catch (e: IOException) {
            throw ApiError(0, "تعذر الوصول إلى السيرفر", "Cannot reach the server")
        }
        res.use { r ->
            val text = r.body?.string().orEmpty()
            val json = runCatching { JSONTokener(text).nextValue() }.getOrNull()
            if (!r.isSuccessful) {
                val d = (json as? JSONObject)?.optJSONObject("detail")
                throw ApiError(r.code, d?.optString("ar") ?: "خطأ من السيرفر ${r.code}", d?.optString("en") ?: "Server error ${r.code}")
            }
            json ?: JSONObject()
        }
    }
}

fun deviceName(): String = "${Build.MANUFACTURER} ${Build.MODEL}".trim()

// ---- small JSON helpers -------------------------------------------------------------------------
fun JSONObject.obj(k: String): JSONObject = optJSONObject(k) ?: JSONObject()
fun JSONObject.arr(k: String): List<JSONObject> = optJSONArray(k).objects()
fun JSONArray?.objects(): List<JSONObject> = if (this == null) emptyList() else (0 until length()).mapNotNull { optJSONObject(it) }
fun JSONArray?.strings(): List<String> = if (this == null) emptyList() else (0 until length()).map { optString(it) }
fun JSONObject.num(k: String): Double? = if (isNull(k)) null else optDouble(k).takeIf { !it.isNaN() }
fun JSONObject.str(k: String): String = if (isNull(k)) "" else optString(k)
fun json(vararg p: Pair<String, Any?>) = JSONObject().apply { p.forEach { put(it.first, it.second ?: JSONObject.NULL) } }
