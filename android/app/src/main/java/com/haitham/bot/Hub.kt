package com.haitham.bot

import android.content.Context
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONArray
import org.json.JSONObject

enum class Link { OFF, CONNECTING, ON }

data class Ui(
    val ready: Boolean = false,
    val paired: Boolean = false,
    val link: Link = Link.OFF,
    val state: JSONObject? = null,
    val settings: JSONObject? = null,
    val schema: JSONObject? = null,
    val events: List<JSONObject> = emptyList(),
    val message: Pair<Boolean, String>? = null,      // (isError, text)
    val arabic: Boolean = true,
    val busy: Boolean = false,
    val local: Boolean = false,                      // the engine runs on this phone
    val engineError: String? = null,
    val revision: Int = 0,                           // bumped when lists should be reloaded
)

/** One live connection to the server, shared by the screens and the alert service. */
object Hub {
    val ui = MutableStateFlow(Ui())
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    lateinit var vault: Vault
        private set
    private lateinit var app: Context
    private var server: Server? = null
    private var api: Api? = null
    private var socket: WebSocket? = null
    private var loop: Job? = null
    private val holders = mutableSetOf<String>()
    private var lostAt = 0L
    private var saidLost = false

    fun init(ctx: Context) {
        if (::app.isInitialized) return
        app = ctx.applicationContext
        vault = Vault(app)
        server = vault.load()
        api = server?.let { Api(it.url, it.fingerprint, it.token) }
        ui.update { it.copy(ready = true, paired = server != null || vault.local, local = vault.local, arabic = vault.arabic) }
    }

    val ar get() = ui.value.arabic
    fun t(a: String, e: String) = if (ar) a else e

    fun setArabic(v: Boolean) { vault.arabic = v; ui.update { it.copy(arabic = v) } }
    fun say(text: String, error: Boolean = false) = ui.update { it.copy(message = error to text) }
    fun clearMessage() = ui.update { it.copy(message = null) }

    // ---- engine on this phone --------------------------------------------------------------------
    fun startLocal() {
        vault.local = true
        ui.update { it.copy(paired = true, local = true, engineError = null, message = null) }
        AlertService.start(app)
    }

    /** Called by the service once the engine inside the app is listening. */
    fun attach(s: Server) {
        loop?.cancel(); loop = null
        socket?.cancel(); socket = null
        server = s
        api = Api(s.url, s.fingerprint, s.token)
        ui.update { it.copy(engineError = null, link = Link.CONNECTING) }
        if (holders.isNotEmpty()) hold(holders.first())
    }

    fun engineFailed(why: String) = ui.update { it.copy(engineError = why, link = Link.OFF) }

    // ---- connection ------------------------------------------------------------------------------
    /** The link stays open while a screen or the alert service needs it. */
    fun hold(who: String) {
        holders += who
        if (loop?.isActive != true && server != null) loop = scope.launch { connectLoop() }
    }

    fun release(who: String) {
        holders -= who
        if (holders.isEmpty()) { loop?.cancel(); loop = null; socket?.cancel(); socket = null; ui.update { it.copy(link = Link.OFF) } }
    }

    private suspend fun connectLoop() {
        var wait = 1000L
        while (scope.isActive) {
            val a = api ?: return
            if (ui.value.link == Link.ON) { wait = 1000L; delay(1000); continue }
            ui.update { it.copy(link = Link.CONNECTING) }
            if (lostAt == 0L) lostAt = System.currentTimeMillis()
            try {
                val settings = a.call("GET", "/api/settings") as JSONObject
                val schema = ui.value.schema ?: a.call("GET", "/api/schema") as JSONObject
                val st = a.call("GET", "/api/state") as JSONObject
                ui.update { it.copy(settings = settings, schema = schema, state = st) }
                catchUp(a)
                socket?.cancel()
                socket = a.http.newWebSocket(a.request("/ws").build(), listener)
                delay(8000)
            } catch (e: ApiError) {
                if (e.status == 401 && !ui.value.local) { forget(); say(t("أُلغي ربط هذا الجهاز. اربطه من جديد", "This phone was unpaired. Pair it again"), true); return }
            }
            if (ui.value.link != Link.ON) {
                if (!ui.value.local && !saidLost && System.currentTimeMillis() - lostAt > 180_000) {
                    saidLost = true
                    if (notifyOn("connection")) Alerts.show(app, 1, t("انقطع الاتصال بالسيرفر", "Server unreachable"), t("تحقق من السيرفر أو من إنترنت الجوال", "Check the server or the phone's internet"), true)
                }
                delay(wait); wait = (wait * 2).coerceAtMost(60_000)
            }
        }
    }

    private val listener = object : WebSocketListener() {
        override fun onMessage(webSocket: WebSocket, text: String) {
            val j = runCatching { JSONObject(text) }.getOrNull() ?: return
            scope.launch {
                if (webSocket !== socket) return@launch
                when (j.optString("type")) {
                    "state" -> {
                        if (saidLost) Alerts.cancel(app, 1)
                        lostAt = 0; saidLost = false
                        ui.update { it.copy(link = Link.ON, state = j.obj("state")) }
                    }
                    "event" -> onEvent(j.obj("event"), true)
                }
            }
        }

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) = down(webSocket)
        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) { webSocket.close(1000, null); down(webSocket) }

        private fun down(ws: WebSocket) {
            scope.launch { if (ws === socket) { socket = null; ui.update { it.copy(link = Link.CONNECTING) } } }
        }
    }

    /** Alerts that happened while the phone was offline. */
    private suspend fun catchUp(a: Api) {
        val first = vault.lastEvent == 0L
        val rows = (a.call("GET", "/api/events?after=${if (first) 0 else vault.lastEvent}&limit=100") as JSONArray).objects()
        if (first) { vault.lastEvent = rows.maxOfOrNull { it.optLong("id") } ?: 0; ui.update { it.copy(events = rows) }; return }
        rows.reversed().forEach { onEvent(it, System.currentTimeMillis() / 1000.0 - it.optDouble("ts") < 12 * 3600) }
        if (ui.value.events.isEmpty()) ui.update { it.copy(events = (a.call("GET", "/api/events?limit=100") as JSONArray).objects()) }
    }

    private fun notifyOn(k: String): Boolean = vault.alerts && ui.value.settings?.obj("notify")?.optBoolean(k, true) != false

    private fun onEvent(e: JSONObject, alert: Boolean) {
        val id = e.optLong("id")
        if (id <= vault.lastEvent) return
        vault.lastEvent = id
        ui.update { it.copy(events = (listOf(e) + it.events).take(150), revision = it.revision + 1) }
        val kind = when (val k = e.str("kind")) { "bot" -> "risk"; "proposal" -> "signal"; else -> k }
        if (alert && kind != "audit" && kind != "order" && notifyOn(kind)) {
            val l = if (ar) "ar" else "en"
            Alerts.show(app, (id % 1_000_000).toInt() + 10, e.str(l), e.str("body_$l"), e.str("level") in setOf("risk", "error", "loss", "warn") || kind == "signal")
        }
    }

    // ---- calls -----------------------------------------------------------------------------------
    suspend fun get(path: String): Any = (api ?: throw ApiError(0, "غير مربوط", "Not paired")).call("GET", path)

    fun load(path: String, then: (JSONObject) -> Unit) {
        scope.launch { try { then(get(path) as JSONObject) } catch (e: ApiError) { say(if (ar) e.ar else e.en, true) } }
    }

    /** Runs an action, shows the server's own explanation on failure, and refreshes the screen. */
    fun act(method: String, path: String, body: JSONObject? = null, ok: String? = null, then: (JSONObject) -> Unit = {}) {
        if (ui.value.busy) return
        ui.update { it.copy(busy = true) }
        scope.launch {
            try {
                val r = (api ?: return@launch).call(method, path, body) as? JSONObject ?: JSONObject()
                if (r.has("ok") && !r.optBoolean("ok")) {
                    say(r.str(if (ar) "ar" else "en").ifBlank { t("لم يكتمل الإجراء", "The action did not complete") }, true)
                } else {
                    if (path == "/api/settings") ui.update { it.copy(settings = r) }
                    ok?.let { say(it) }
                    then(r)
                }
                refresh()
            } catch (e: ApiError) {
                say(if (ar) e.ar else e.en, true)
            } finally {
                ui.update { it.copy(busy = false) }
            }
        }
    }

    suspend fun refresh() {
        runCatching {
            val st = get("/api/state") as JSONObject
            val se = get("/api/settings") as JSONObject
            ui.update { it.copy(state = st, settings = se, revision = it.revision + 1) }
        }
    }

    fun save(patch: JSONObject) = act("PUT", "/api/settings", patch, t("تم الحفظ", "Saved"))

    fun pair(text: String) {
        val p = PairCode.parse(text) ?: return say(t("نص الربط غير مكتمل. انسخ السطر كله بدءًا من HB1", "The pairing text is incomplete. Copy the whole line starting with HB1"), true)
        ui.update { it.copy(busy = true) }
        scope.launch {
            try {
                val url = Server(p.host, p.port, p.fingerprint, "").url
                val r = Api(url, p.fingerprint, null).call("POST", "/api/pair", json("code" to p.code, "device" to deviceName())) as JSONObject
                val s = Server(p.host, p.port, p.fingerprint, r.getString("token"))
                vault.save(s)
                server = s
                api = Api(s.url, s.fingerprint, s.token)
                ui.update { it.copy(paired = true, message = null) }
                hold("ui")
            } catch (e: ApiError) {
                say(if (e.status == 0) t("تعذر الوصول إلى السيرفر. تأكد أن المنفذ ${p.port} مفتوح", "Cannot reach the server. Check that port ${p.port} is open") else if (ar) e.ar else e.en, true)
            } finally {
                ui.update { it.copy(busy = false) }
            }
        }
    }

    fun forget() {
        loop?.cancel(); loop = null
        socket?.cancel(); socket = null
        if (vault.local) { vault.local = false; LocalEngine.stop() }
        vault.clear(); server = null; api = null
        ui.update { Ui(ready = true, arabic = it.arabic) }
        AlertService.stop(app)
    }
}
