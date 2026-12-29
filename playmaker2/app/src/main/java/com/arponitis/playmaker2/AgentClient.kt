package com.arponitis.playmaker2

import android.content.Context
import android.graphics.Rect
import android.util.DisplayMetrics
import android.util.Log
import android.view.WindowManager
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Agent loop on the phone: connect to the brain, send goal +
 * observation, execute one action at a time, send the next observation.
 *
 * Safety, enforced phone-side regardless of what the brain says:
 * - Confirm gate: brain-flagged actions AND locally-detected
 *   send/pay/delete/purchase/login labels need explicit overlay approval.
 *   Coordinate (vision) taps gate on their claimed label; unlabeled
 *   coordinate taps always gate.
 * - App allowlist: if configured, actions only execute while an
 *   allowlisted app (or launcher/systemui/ourselves) is foreground;
 *   open_app to a non-allowlisted package is refused.
 * - Password fields: never typed (also enforced in the service).
 *
 * M3 Skydive feel:
 * - Narration: brain's redacted line is spoken via [Narrator] (mutable).
 * - Pre-tap highlight ring ~350ms before tap/long-press (configurable,
 *   0 disables), coordinate taps included.
 * - Interrupt: [pause] (bubble / volume-down) cancels the in-flight
 *   step — a pending confirm is denied, a highlighted tap never fires,
 *   an action arriving while paused is discarded. [resume] re-sends a
 *   fresh observation; the brain re-plans, never blind-retries.
 * - Vision fallback: brain screenshot_request -> MediaProjection
 *   one-shot -> screenshot message, or screenshot_unavailable when
 *   consent is missing (brain falls back to tree planning).
 * STOP on the bubble / Stop agent button closes the socket mid-loop.
 */
object AgentClient {

    private const val TAG = "PlayMaker2.Agent"
    const val PREFS = "playmaker2"
    const val KEY_BRAIN_URL = "brain_url"
    const val KEY_ALLOWLIST = "allowlist"
    const val KEY_HIGHLIGHT_MS = "highlight_ms"
    const val DEFAULT_BRAIN_URL = "ws://192.168.1.10:8765/session"
    const val DEFAULT_HIGHLIGHT_MS = 350L

    // Mirrors brain CONFIRM_PATTERNS (Policy.kt); phone does not
    // trust the brain's needs_confirm flag alone, and no brain
    // message can disable this gate (M4).
    private val CONFIRM_RE get() = Policy.CONFIRM_RE

    @Volatile var running = false
        private set
    @Volatile var paused = false
        private set
    private var thread: Thread? = null
    private var client: WsClient? = null
    private val pauseLock = Object()

    // Pending confirm gate, so pause() can deny it immediately.
    @Volatile private var confirmLatch: CountDownLatch? = null
    @Volatile private var confirmApproved = false

    fun allowlist(context: Context): Set<String> {
        val raw = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .getString(KEY_ALLOWLIST, "") ?: ""
        return raw.split(',', '\n').map { it.trim().lowercase() }
            .filter { it.isNotEmpty() }.toSet()
    }

    fun highlightMs(context: Context): Long =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .getLong(KEY_HIGHLIGHT_MS, DEFAULT_HIGHLIGHT_MS)

    private fun packageAllowed(context: Context, pkg: String): Boolean {
        val allow = allowlist(context)
        if (allow.isEmpty()) return true
        val p = pkg.lowercase()
        if (p == context.packageName || p.contains("launcher") ||
            p == "com.android.systemui") return true
        return allow.any { p == it || p.contains(it) }
    }

    // ------------------------------------------------------------- pause

    /** Take over: cancel the in-flight step immediately. */
    fun pause() {
        if (!running || paused) return
        paused = true
        Narrator.stop()
        SessionService.instance?.hideHighlight()
        // A pending confirm gate is denied, never left hanging.
        confirmApproved = false
        confirmLatch?.countDown()
        SessionService.instance?.setAgentStatus(
            "Paused — you have control. Resume when ready.")
        SessionService.instance?.refreshBubbleButtons()
        // Tell the brain (trace); its "paused" reply is handled in loop.
        try {
            client?.sendText(JSONObject().put("type", "pause").toString())
        } catch (_: Exception) { /* socket may be mid-reply; resume resyncs */ }
    }

    fun resume() {
        if (!paused) return
        synchronized(pauseLock) {
            paused = false
            pauseLock.notifyAll()
        }
        SessionService.instance?.setAgentStatus("Resuming…")
        SessionService.instance?.refreshBubbleButtons()
    }

    /** Block the agent thread while paused. False if stopped meanwhile. */
    private fun waitWhilePaused(): Boolean {
        synchronized(pauseLock) {
            while (paused && running) {
                try { pauseLock.wait(500) } catch (_: InterruptedException) {}
            }
        }
        return running
    }

    // --------------------------------------------------------------- run

    /**
     * Run a goal on a worker thread. [onLog] is called from that thread;
     * UI callers must post to the main thread themselves.
     */
    fun runGoal(context: Context, goal: String, brainUrl: String,
                onLog: (String) -> Unit) {
        if (running) { onLog("Agent already running"); return }
        if (Policy.killSwitchOn(context)) {
            onLog("Master kill switch is ON — re-enable in the app first")
            return
        }
        if (Policy.sessionExpired(context)) {
            onLog("Session grant expired — restart the session in the app")
            return
        }
        running = true
        paused = false
        thread = Thread {
            val service = PlayMakerAccessibilityService.instance
            if (service == null) {
                onLog("Accessibility service is OFF — grant it first")
                running = false
                return@Thread
            }
            val ws = WsClient(brainUrl, Policy.pairingToken(context))
            client = ws
            try {
                onLog("Connecting to brain $brainUrl …")
                ws.connect()
                onLog("Connected. Goal: $goal")
                SessionService.instance?.setAgentStatus("Goal: $goal")
                Narrator.speak(context, "Goal: $goal")
                ws.sendText(JSONObject()
                    .put("type", "goal")
                    .put("goal", goal)
                    // Narrows the brain only; phone policy below is
                    // authoritative and cannot be widened by reply.
                    .put("allowlist", org.json.JSONArray(
                        allowlist(context).toList()))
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
                paused = false
                SessionService.instance?.hideHighlight()
                SessionService.instance?.setAgentStatus("Agent idle")
                SessionService.instance?.refreshBubbleButtons()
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
                "paused" -> {
                    // Brain acked our pause. Hold until Resume, then
                    // resync with a fresh observation.
                    if (paused) {
                        if (!waitWhilePaused()) return
                        sendResume(service, ws, onLog)
                    }
                }
                "screenshot_request" -> {
                    if (paused) {
                        onLog("⏸ Discarded screenshot request while paused")
                        if (!waitWhilePaused()) return
                        sendResume(service, ws, onLog)
                        continue
                    }
                    onLog("📷 Brain: tree too thin (${msg.optString("reason")})" +
                        " — screenshot requested")
                    SessionService.instance?.setAgentStatus(
                        "Looking at the screen (vision)…")
                    Narrator.speak(context, msg.optString("narration"))
                    handleScreenshotRequest(context, service, ws, onLog)
                }
                "action" -> {
                    if (paused) {
                        // In-flight step cancelled by take-over: never
                        // execute an action decided before the pause.
                        onLog("⏸ Discarded in-flight action while paused")
                        if (!waitWhilePaused()) return
                        sendResume(service, ws, onLog)
                        continue
                    }
                    val action = msg.getJSONObject("action")
                    val target = msg.optJSONObject("target")
                    val raw = action.optString("raw", action.optString("kind"))
                    val visionTag = if (msg.optBoolean("vision")) " 👁" else ""
                    onLog("Step ${msg.optInt("step")}: $raw$visionTag")
                    if (msg.optBoolean("vision_budget_exceeded")) {
                        onLog("⚠ Vision budget exceeded: " +
                            "${(msg.optDouble("vision_fraction") * 100).toInt()}% " +
                            "of steps used vision (>20%)")
                    }
                    SessionService.instance?.setAgentStatus(
                        "Step ${msg.optInt("step")}: $raw$visionTag")
                    Narrator.speak(context, msg.optString("narration"))

                    val result = executeGated(context, service, action, target,
                                              msg.optBoolean("needs_confirm"),
                                              onLog)
                    onLog("  -> $result")
                    sendObservationOrResume(service, ws, result, onLog)
                }
                "done" -> {
                    onLog("✅ Done: ${msg.optString("summary")}")
                    Narrator.speak(context, msg.optString("narration")
                        .ifBlank { "Done. ${msg.optString("summary")}" })
                    return
                }
                "fail" -> {
                    onLog("❌ Failed: ${msg.optString("reason")}")
                    Narrator.speak(context, msg.optString("narration")
                        .ifBlank { "Failed. ${msg.optString("reason")}" })
                    return
                }
                "ask_user" -> {
                    onLog("🤔 Brain asks: ${msg.optString("question")}")
                    SessionService.instance?.setAgentStatus(
                        "Needs you: ${msg.optString("question")}")
                    Narrator.speak(context, msg.optString("narration")
                        .ifBlank { "I need you. ${msg.optString("question")}" })
                    return
                }
                else -> onLog("Unknown brain message: $text")
            }
        }
    }

    /** Settle, then next observation — or resume-resync if paused. */
    private fun sendObservationOrResume(
        service: PlayMakerAccessibilityService, ws: WsClient,
        result: String, onLog: (String) -> Unit
    ) {
        // Let the UI settle before snapshotting, in slices so a pause
        // during settle is honored before anything else is sent.
        var waited = 0L
        while (waited < 700 && running && !paused) {
            Thread.sleep(100)
            waited += 100
        }
        if (!running) return
        if (paused) {
            if (!waitWhilePaused()) return
            sendResume(service, ws, onLog)
            return
        }
        ws.sendText(JSONObject()
            .put("type", "observation")
            .put("observation", service.snapshotObservation())
            .put("last_result", result)
            .toString())
    }

    private fun sendResume(service: PlayMakerAccessibilityService,
                           ws: WsClient, onLog: (String) -> Unit) {
        onLog("▶ Resumed — fresh observation sent, brain re-plans")
        SessionService.instance?.setAgentStatus("Resumed")
        ws.sendText(JSONObject()
            .put("type", "resume")
            .put("observation", service.snapshotObservation())
            .put("last_result", "user paused, took over, and resumed")
            .toString())
    }

    // ---------------------------------------------------- vision capture

    private fun handleScreenshotRequest(
        context: Context, service: PlayMakerAccessibilityService,
        ws: WsClient, onLog: (String) -> Unit
    ) {
        val latch = CountDownLatch(1)
        var b64: String? = null
        var width = 0
        var height = 0
        var error = ""
        Screenshotter.captureForVision(
            context,
            promoteToMediaProjectionFgs = {
                SessionService.instance?.promoteForCapture()
            }
        ) { captured, w, h, err ->
            b64 = captured; width = w; height = h; error = err
            latch.countDown()
        }
        val capturedInTime = latch.await(8, TimeUnit.SECONDS)
        if (!running) return
        if (paused) {
            // Paused mid-capture: discard, resync on resume.
            if (!waitWhilePaused()) return
            sendResume(service, ws, onLog)
            return
        }
        if (capturedInTime && b64 != null) {
            onLog("📷 Screenshot captured (${width}x$height), sending to vision")
            ws.sendText(JSONObject()
                .put("type", "screenshot")
                .put("image_b64", b64)
                .put("image_mime", "image/jpeg")
                .put("width", width)
                .put("height", height)
                .put("observation", service.snapshotObservation())
                .put("last_result", "screenshot captured")
                .toString())
        } else {
            val reason = if (!capturedInTime) "capture timed out" else error
            onLog("📷 Screenshot unavailable: $reason " +
                "(grant screen capture before the goal; consent is " +
                "single-use on Android 14+)")
            SessionService.instance?.setAgentStatus(
                "Vision unavailable: $reason")
            ws.sendText(JSONObject()
                .put("type", "screenshot_unavailable")
                .put("reason", reason)
                .put("observation", service.snapshotObservation())
                .toString())
        }
    }

    // ---------------------------------------------------------- execute

    private fun executeGated(context: Context,
                             service: PlayMakerAccessibilityService,
                             action: JSONObject, target: JSONObject?,
                             brainNeedsConfirm: Boolean,
                             onLog: (String) -> Unit): String {
        val kind = action.optString("kind")
        if (Policy.killSwitchOn(context)) {
            return "Refused: master kill switch is on"
        }
        if (Policy.sessionExpired(context)) {
            return "Refused: session grant expired"
        }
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

        val isCoordinate = kind in listOf("tap_xy", "long_press_xy")
        val label = if (isCoordinate) action.optString("label")
                    else target?.optString("label") ?: ""
        val localConfirm = when {
            isCoordinate -> label.isBlank() || CONFIRM_RE.containsMatchIn(label)
            kind in listOf("tap", "long_press", "type") ->
                CONFIRM_RE.containsMatchIn(label)
            else -> false
        }
        if (brainNeedsConfirm || localConfirm) {
            val description = "${action.optString("raw")}  (\"$label\")"
            onLog("⏸ Confirm gate: $description")
            Narrator.speak(context, "Confirmation needed: $label")
            if (!requestConfirm(description)) {
                return if (paused) "Paused by user at confirm gate; " +
                    "action cancelled"
                else "User denied confirm gate for \"$label\""
            }
            onLog("▶ Approved by user")
        }

        // Pre-tap highlight ring: show where the tap will land, briefly,
        // then tap. Pause during the ring cancels the tap.
        if (kind in listOf("tap", "long_press", "tap_xy", "long_press_xy")) {
            val ms = highlightMs(context)
            if (ms > 0) {
                showHighlightFor(context, action, target)
                var waited = 0L
                while (waited < ms && running && !paused) {
                    Thread.sleep(minOf(50L, ms - waited))
                    waited += 50
                }
                SessionService.instance?.hideHighlight()
                if (paused) return "Paused by user before tap; action cancelled"
                if (!running) return "Stopped before tap"
            }
        }
        if (paused) return "Paused by user; action cancelled"
        return service.executeAction(action, target)
    }

    private fun showHighlightFor(context: Context, action: JSONObject,
                                 target: JSONObject?) {
        val session = SessionService.instance ?: return
        val bounds = target?.optJSONArray("bounds")
        if (bounds != null && bounds.length() == 4) {
            session.showHighlight(Rect(bounds.optInt(0), bounds.optInt(1),
                                       bounds.optInt(2), bounds.optInt(3)))
            return
        }
        // Coordinate (vision) tap: normalized 0-1000 -> pixels, ring
        // around the point.
        val wm = context.getSystemService(WindowManager::class.java)
        val metrics = DisplayMetrics()
        @Suppress("DEPRECATION")
        wm.defaultDisplay.getRealMetrics(metrics)
        val cx = action.optInt("x") / 1000f * metrics.widthPixels
        val cy = action.optInt("y") / 1000f * metrics.heightPixels
        val r = (metrics.density * 36).toInt()
        session.showHighlight(Rect((cx - r).toInt(), (cy - r).toInt(),
                                   (cx + r).toInt(), (cy + r).toInt()))
    }

    /**
     * Blocking confirm via the overlay bubble. Denies on timeout, pause,
     * or when no session/bubble is up — the gate fails closed.
     */
    fun requestConfirm(description: String, timeoutSec: Long = 60): Boolean {
        val session = SessionService.instance ?: return false
        val latch = CountDownLatch(1)
        confirmLatch = latch
        confirmApproved = false
        session.showConfirm(description) { yes ->
            confirmApproved = yes
            latch.countDown()
        }
        val answered = latch.await(timeoutSec, TimeUnit.SECONDS)
        session.hideConfirm()
        confirmLatch = null
        return answered && confirmApproved && !paused
    }

    /**
     * Tier-0 deterministic command (M4 on-device-only mode): open app
     * by name, tap by text, back/home — no brain, no model, works
     * offline. Same phone policy as agent actions: kill switch,
     * session grant, allowlist, and the confirm gate for
     * consequential tap targets. Runs on a worker thread because the
     * confirm gate blocks.
     */
    fun runTier0(context: Context, command: Policy.Tier0Command,
                 onLog: (String) -> Unit) {
        Thread {
            val service = PlayMakerAccessibilityService.instance
            val result = when {
                service == null -> "Accessibility service is OFF"
                Policy.killSwitchOn(context) ->
                    "Refused: master kill switch is on"
                Policy.sessionExpired(context) ->
                    "Refused: session grant expired"
                command.kind == "open_app" &&
                    allowlist(context).isNotEmpty() &&
                    allowlist(context).none {
                        command.arg.lowercase() == it ||
                            command.arg.lowercase().contains(it) } ->
                    "Refused: \"${command.arg}\" not in app allowlist"
                command.kind == "tap_text" &&
                    !packageAllowed(context, service.foregroundPackage()) ->
                    "Refused: ${service.foregroundPackage()} not in " +
                        "app allowlist"
                command.kind == "tap_text" &&
                    CONFIRM_RE.containsMatchIn(command.arg) &&
                    !requestConfirm("tap \"${command.arg}\" (Tier-0)") ->
                    "User denied confirm gate for \"${command.arg}\""
                else -> when (command.kind) {
                    "open_app" -> service.openApp(command.arg)
                    "tap_text" -> service.tapByText(command.arg)
                    "back" -> if (service.goBack()) "Back" else "Back failed"
                    "home" -> if (service.goHome()) "Home" else "Home failed"
                    else -> "Unknown Tier-0 command: ${command.kind}"
                }
            }
            onLog("Tier-0 ${command.kind} ${command.arg}: $result")
            SessionService.instance?.setAgentStatus(result)
        }.apply { isDaemon = true; start() }
    }

    fun stop() {
        running = false
        synchronized(pauseLock) {
            paused = false
            pauseLock.notifyAll()
        }
        confirmLatch?.countDown()
        Narrator.stop()
        SessionService.instance?.hideHighlight()
        client?.close()
        thread?.interrupt()
    }
}
