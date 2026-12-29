package com.arponitis.playmaker2

import android.content.Context
import android.util.Log
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * M1 agent loop on the phone: connect to the brain, send goal +
 * observation, execute one action at a time, send the next observation.
 *
 * Safety, enforced phone-side regardless of what the brain says:
 * - Confirm gate: brain-flagged actions AND locally-detected
 *   send/pay/delete/purchase/login labels need explicit overlay approval.
 * - App allowlist: if configured, actions only execute while an
 *   allowlisted app (or launcher/systemui/ourselves) is foreground;
 *   open_app to a non-allowlisted package is refused.
 * - Password fields: never typed (also enforced in the service).
 * STOP on the bubble / Stop agent button closes the socket mid-loop.
 */
object AgentClient {

    private const val TAG = "PlayMaker2.Agent"
    const val PREFS = "playmaker2"
    const val KEY_BRAIN_URL = "brain_url"
    const val KEY_ALLOWLIST = "allowlist"
    const val DEFAULT_BRAIN_URL = "ws://192.168.1.10:8765/session"

    // Mirrors brain CONFIRM_PATTERNS; phone does not trust brain alone.
    private val CONFIRM_RE = Regex(
        """\b(send|pay|payment|delete|remove|purchase|buy|place order|checkout|log ?in|sign in|transfer|confirm|subscribe|book|call)\b""",
        RegexOption.IGNORE_CASE
    )

    @Volatile var running = false
        private set
    private var thread: Thread? = null
    private var client: WsClient? = null

    fun allowlist(context: Context): Set<String> {
        val raw = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .getString(KEY_ALLOWLIST, "") ?: ""
        return raw.split(',', '\n').map { it.trim().lowercase() }
            .filter { it.isNotEmpty() }.toSet()
    }

    private fun packageAllowed(context: Context, pkg: String): Boolean {
        val allow = allowlist(context)
        if (allow.isEmpty()) return true
        val p = pkg.lowercase()
        if (p == context.packageName || p.contains("launcher") ||
            p == "com.android.systemui") return true
        return allow.any { p == it || p.contains(it) }
    }

    /**
     * Run a goal on a worker thread. [onLog] is called from that thread;
     * UI callers must post to the main thread themselves.
     */
    fun runGoal(context: Context, goal: String, brainUrl: String,
                onLog: (String) -> Unit) {
        if (running) { onLog("Agent already running"); return }
        running = true
        thread = Thread {
            val service = PlayMakerAccessibilityService.instance
            if (service == null) {
                onLog("Accessibility service is OFF — grant it first")
                running = false
                return@Thread
            }
            val ws = WsClient(brainUrl)
            client = ws
            try {
                onLog("Connecting to brain $brainUrl …")
                ws.connect()
                onLog("Connected. Goal: $goal")
                SessionService.instance?.setAgentStatus("Goal: $goal")
                ws.sendText(JSONObject()
                    .put("type", "goal")
                    .put("goal", goal)
                    .put("observation", service.snapshotObservation())
                    .toString())
                loop(context, service, ws, onLog)
            } catch (e: Exception) {
                if (running) onLog("Agent error: ${e.message}")
                Log.w(TAG, "agent loop ended", e)
            } finally {
                ws.close()
                client = null
                running = false
                SessionService.instance?.setAgentStatus("Agent idle")
            }
        }.apply { isDaemon = true; start() }
    }

    private fun loop(context: Context, service: PlayMakerAccessibilityService,
                     ws: WsClient, onLog: (String) -> Unit) {
        while (running) {
            val text = ws.readText() ?: run {
                onLog("Brain disconnected"); return
            }
            val msg = JSONObject(text)
            when (msg.optString("type")) {
                "action" -> {
                    val action = msg.getJSONObject("action")
                    val target = msg.optJSONObject("target")
                    val raw = action.optString("raw", action.optString("kind"))
                    onLog("Step ${msg.optInt("step")}: $raw")
                    SessionService.instance?.setAgentStatus(
                        "Step ${msg.optInt("step")}: $raw")

                    val result = executeGated(context, service, action, target,
                                              msg.optBoolean("needs_confirm"),
                                              onLog)
                    onLog("  -> $result")
                    // Let the UI settle before snapshotting the result.
                    Thread.sleep(700)
                    ws.sendText(JSONObject()
                        .put("type", "observation")
                        .put("observation", service.snapshotObservation())
                        .put("last_result", result)
                        .toString())
                }
                "done" -> { onLog("✅ Done: ${msg.optString("summary")}"); return }
                "fail" -> { onLog("❌ Failed: ${msg.optString("reason")}"); return }
                "ask_user" -> {
                    onLog("🤔 Brain asks: ${msg.optString("question")}")
                    SessionService.instance?.setAgentStatus(
                        "Needs you: ${msg.optString("question")}")
                    return
                }
                else -> onLog("Unknown brain message: $text")
            }
        }
    }

    private fun executeGated(context: Context,
                             service: PlayMakerAccessibilityService,
                             action: JSONObject, target: JSONObject?,
                             brainNeedsConfirm: Boolean,
                             onLog: (String) -> Unit): String {
        val kind = action.optString("kind")
        // Allowlist: foreground app must be allowed (open_app checked by
        // target name/package against the same list).
        if (kind == "open_app") {
            val app = action.optString("app")
            val allow = allowlist(context)
            if (allow.isNotEmpty() && allow.none {
                    app.lowercase() == it || app.lowercase().contains(it) }) {
                return "Refused: \"$app\" not in app allowlist"
            }
        } else if (!packageAllowed(context, service.foregroundPackage())) {
            return "Refused: ${service.foregroundPackage()} not in app allowlist"
        }

        val label = target?.optString("label") ?: ""
        val localConfirm = kind in listOf("tap", "long_press", "type") &&
            CONFIRM_RE.containsMatchIn(label)
        if (brainNeedsConfirm || localConfirm) {
            val description = "${action.optString("raw")}  (\"$label\")"
            onLog("⏸ Confirm gate: $description")
            if (!requestConfirm(description)) {
                return "User denied confirm gate for \"$label\""
            }
            onLog("▶ Approved by user")
        }
        return service.executeAction(action, target)
    }

    /**
     * Blocking confirm via the overlay bubble. Denies on timeout or when
     * no session/bubble is up — the gate fails closed.
     */
    fun requestConfirm(description: String, timeoutSec: Long = 60): Boolean {
        val session = SessionService.instance ?: return false
        val latch = CountDownLatch(1)
        var approved = false
        session.showConfirm(description) { yes ->
            approved = yes
            latch.countDown()
        }
        val answered = latch.await(timeoutSec, TimeUnit.SECONDS)
        session.hideConfirm()
        return answered && approved
    }

    fun stop() {
        running = false
        client?.close()
        thread?.interrupt()
    }
}
