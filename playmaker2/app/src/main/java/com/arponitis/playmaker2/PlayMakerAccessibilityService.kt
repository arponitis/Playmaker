package com.arponitis.playmaker2

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.graphics.Path
import android.graphics.Rect
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.util.Log
import android.util.DisplayMetrics
import android.view.KeyEvent
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * M0: the hands and eyes.
 *
 * - [dumpTree] serializes the active window's UI tree to logcat + a JSON
 *   file in app storage (filesDir/tree-latest.json).
 * - [tapByText] finds a node by visible text / contentDescription and taps
 *   it, preferring ACTION_CLICK and falling back to a gesture at the
 *   node's bounds center (launcher icons often need the gesture path).
 *
 * M1 adds [snapshotObservation] + [executeAction] for the brain loop.
 * The static [instance] is set on connect so the activity / overlay /
 * agent client (same process) can call in directly.
 */
class PlayMakerAccessibilityService : AccessibilityService() {

    companion object {
        private const val TAG = "PlayMaker2.A11y"
        private val SECRET_FIELD_RE = Regex(
            """\b(password|passcode|otp|one[- ]time code|verification code|security code|pin|cvv|cvc|card number)\b""",
            RegexOption.IGNORE_CASE)
        @Volatile var instance: PlayMakerAccessibilityService? = null
            private set
    }

    override fun onServiceConnected() {
        instance = this
        Log.i(TAG, "connected")
    }

    override fun onDestroy() {
        if (instance === this) instance = null
        super.onDestroy()
    }

    override fun onInterrupt() { /* required override */ }

    /**
     * M3 volume-key interrupt (needs flagRequestFilterKeyEvents +
     * canRequestFilterKeyEvents in the service config; after updating
     * the app you may need to toggle the accessibility service off/on
     * once for Android to apply the new config).
     *
     * While the agent runs: Volume Down = pause/take over (consumed),
     * Volume Up = resume (consumed only when paused, so normal volume
     * control is untouched otherwise).
     */
    override fun onKeyEvent(event: KeyEvent): Boolean {
        if (!AgentClient.running || event.action != KeyEvent.ACTION_DOWN) {
            return false
        }
        return when (event.keyCode) {
            KeyEvent.KEYCODE_VOLUME_DOWN -> {
                if (!AgentClient.paused) AgentClient.pause()
                true
            }
            KeyEvent.KEYCODE_VOLUME_UP -> {
                if (AgentClient.paused) {
                    AgentClient.resume()
                    true
                } else false
            }
            else -> false
        }
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        // M0 only logs window changes; the agent loop (M1) subscribes here.
        if (event?.eventType == AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED) {
            Log.d(TAG, "window: ${event.packageName} / ${event.className}")
        }
    }

    // ---------------------------------------------------------------- tree

    /** Dump the active window tree. Returns a human-readable result line. */
    fun dumpTree(): String {
        val root = rootInActiveWindow
            ?: return "No active window (is another app in the foreground?)"
        val json = nodeToJson(root, 0)
        val pretty = json.toString(2)
        // M4: dump is already password-free + redacted in nodeToJson;
        // logcat gets the same redacted text, never raw screen content.
        Log.i(TAG, "UI tree for ${root.packageName}:\n$pretty")
        val file = File(filesDir, "tree-latest.json")
        file.writeText(pretty)
        File(filesDir, "tree-${System.currentTimeMillis()}.json")
            .writeText(pretty)
        // Retention: keep latest + newest 4 timestamped dumps.
        filesDir.listFiles { f -> f.name.startsWith("tree-") &&
            f.name != "tree-latest.json" }
            ?.sortedByDescending { it.lastModified() }
            ?.drop(4)?.forEach { it.delete() }
        return "Tree dumped: ${countNodes(root)} nodes -> ${file.absolutePath}"
    }

    private fun countNodes(node: AccessibilityNodeInfo): Int {
        var n = 1
        for (i in 0 until node.childCount) node.getChild(i)?.let { n += countNodes(it) }
        return n
    }

    private fun nodeToJson(node: AccessibilityNodeInfo, depth: Int): JSONObject {
        val bounds = Rect().also { node.getBoundsInScreen(it) }
        // M4 fix: password contents are NEVER serialized (an earlier
        // version put node.text here despite the comment below), and
        // other screen text is redacted before dump/log.
        val text = if (node.isPassword) "[password field]"
            else node.text?.toString()?.let { Policy.redactSensitive(it) }
        val desc = if (node.isPassword) null
            else node.contentDescription?.toString()
                ?.let { Policy.redactSensitive(it) }
        val obj = JSONObject()
            .put("text", text ?: JSONObject.NULL)
            .put("contentDescription", desc ?: JSONObject.NULL)
            .put("className", node.className?.toString() ?: JSONObject.NULL)
            .put("packageName", node.packageName?.toString() ?: JSONObject.NULL)
            .put("viewId", node.viewIdResourceName ?: JSONObject.NULL)
            .put("bounds", JSONArray(listOf(bounds.left, bounds.top, bounds.right, bounds.bottom)))
            .put("clickable", node.isClickable)
            .put("editable", node.isEditable)
            .put("enabled", node.isEnabled)
            .put("visible", node.isVisibleToUser)
            .put("password", node.isPassword)
        if (depth < 40) { // guard against pathological trees
            val children = JSONArray()
            for (i in 0 until node.childCount) {
                node.getChild(i)?.let { children.put(nodeToJson(it, depth + 1)) }
            }
            if (children.length() > 0) obj.put("children", children)
        }
        return obj
    }

    // ----------------------------------------------------------------- tap

    /**
     * Tap the best node matching [query] (exact match first, then
     * case-insensitive contains) on text or contentDescription.
     * Skips our own package so the overlay/main UI can't tap itself.
     */
    fun tapByText(query: String): String {
        if (Policy.killSwitchOn(this)) {
            return "Refused: master kill switch is on"
        }
        val root = rootInActiveWindow ?: return "No active window"
        val matches = mutableListOf<AccessibilityNodeInfo>()
        collectMatches(root, query.trim(), matches)
        if (matches.isEmpty()) return "No node matching \"$query\" on screen"

        // Prefer exact text, then clickable, then smallest area (most specific).
        val target = matches.sortedWith(
            compareByDescending<AccessibilityNodeInfo> {
                it.text?.toString().equals(query, true) ||
                    it.contentDescription?.toString().equals(query, true)
            }.thenByDescending { clickableSelfOrAncestor(it) != null }
                .thenBy { area(it) }
        ).first()

        val label = target.text ?: target.contentDescription ?: query
        val clickable = clickableSelfOrAncestor(target)
        if (clickable != null && clickable.performAction(AccessibilityNodeInfo.ACTION_CLICK)) {
            return "Clicked \"$label\" via ACTION_CLICK"
        }
        // Gesture fallback: tap bounds center. Needed for many launcher
        // icons and custom-drawn UIs that expose no click action.
        val bounds = Rect().also { target.getBoundsInScreen(it) }
        return if (gestureTap(bounds.centerX().toFloat(), bounds.centerY().toFloat())) {
            "Tapped \"$label\" via gesture at (${bounds.centerX()}, ${bounds.centerY()})"
        } else {
            "Found \"$label\" but tap failed"
        }
    }

    private fun collectMatches(
        node: AccessibilityNodeInfo,
        query: String,
        out: MutableList<AccessibilityNodeInfo>
    ) {
        if (node.packageName?.toString() != packageName && node.isVisibleToUser) {
            val text = node.text?.toString()
            val desc = node.contentDescription?.toString()
            if ((!node.isPassword) &&
                (text?.contains(query, ignoreCase = true) == true ||
                    desc?.contains(query, ignoreCase = true) == true)
            ) out.add(node)
        }
        for (i in 0 until node.childCount) node.getChild(i)?.let { collectMatches(it, query, out) }
    }

    private fun clickableSelfOrAncestor(node: AccessibilityNodeInfo): AccessibilityNodeInfo? {
        var cur: AccessibilityNodeInfo? = node
        while (cur != null) {
            if (cur.isClickable && cur.isEnabled) return cur
            cur = cur.parent
        }
        return null
    }

    private fun area(node: AccessibilityNodeInfo): Int {
        val r = Rect().also { node.getBoundsInScreen(it) }
        return r.width() * r.height()
    }

    fun gestureTap(x: Float, y: Float): Boolean {
        if (Policy.killSwitchOn(this)) return false
        val path = Path().apply { moveTo(x, y) }
        val gesture = GestureDescription.Builder()
            .addStroke(GestureDescription.StrokeDescription(path, 0, 60))
            .build()
        return dispatchGesture(gesture, null, null)
    }

    fun goHome(): Boolean =
        !Policy.killSwitchOn(this) && performGlobalAction(GLOBAL_ACTION_HOME)
    fun goBack(): Boolean =
        !Policy.killSwitchOn(this) && performGlobalAction(GLOBAL_ACTION_BACK)

    @Suppress("unused") // used from M1; keeps the API surface documented
    fun setText(node: AccessibilityNodeInfo, text: String): Boolean {
        if (node.isPassword) return false
        val args = android.os.Bundle().apply {
            putCharSequence(
                AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text
            )
        }
        return node.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)
    }


    // ------------------------------------------------- M1: agent snapshot

    /**
     * Compact observation for the brain: flat element list with stable
     * ids (e1..eN, reading order), mirroring brain compaction rules.
     * Password contents are never included; password nodes carry a
     * placeholder label and password=true so both sides refuse them.
     */
    fun snapshotObservation(): JSONObject {
        val root = rootInActiveWindow
        val elements = JSONArray()
        var pkg = ""
        if (root != null) {
            pkg = root.packageName?.toString() ?: ""
            val flat = mutableListOf<JSONObject>()
            collectCompact(root, flat)
            val seen = HashSet<String>()
            val deduped = flat.filter { e ->
                val key = e.optString("label") + e.optJSONArray("bounds")?.toString() +
                    e.optBoolean("clickable") + e.optBoolean("editable")
                seen.add(key)
            }.sortedWith(compareBy(
                { it.optJSONArray("bounds")?.optInt(1) ?: 0 },
                { it.optJSONArray("bounds")?.optInt(0) ?: 0 }
            )).take(120)
            deduped.forEachIndexed { i, e ->
                e.put("id", "e${i + 1}")
                elements.put(e)
            }
        }
        return JSONObject().put("package", pkg).put("elements", elements)
    }

    private fun collectCompact(node: AccessibilityNodeInfo, out: MutableList<JSONObject>) {
        if (node.isVisibleToUser && node.packageName?.toString() != packageName) {
            val label = when {
                node.isPassword -> "[password field]"
                !node.text.isNullOrBlank() -> node.text.toString().trim()
                !node.contentDescription.isNullOrBlank() ->
                    node.contentDescription.toString().trim()
                else -> ""
            }.take(60)
            if (label.isNotEmpty() || node.isClickable || node.isEditable) {
                val bounds = Rect().also { node.getBoundsInScreen(it) }
                out.add(JSONObject()
                    .put("label", label)
                    .put("class", node.className?.toString()?.substringAfterLast('.') ?: "")
                    .put("bounds", JSONArray(listOf(bounds.left, bounds.top, bounds.right, bounds.bottom)))
                    .put("clickable", node.isClickable)
                    .put("editable", node.isEditable)
                    .put("enabled", node.isEnabled)
                    .put("password", node.isPassword))
            }
        }
        for (i in 0 until node.childCount) node.getChild(i)?.let { collectCompact(it, out) }
    }

    fun foregroundPackage(): String =
        rootInActiveWindow?.packageName?.toString() ?: ""

    // -------------------------------------------------- M1: execute action

    /**
     * Execute one brain action. [target] is the brain-resolved element
     * (id/label/bounds) from the snapshot the brain decided on; we
     * re-find the live node by bounds+label and fall back to a gesture
     * at the bounds center. Returns a result line for the next
     * observation. Password nodes are never tapped-for-typing or typed.
     */
    fun executeAction(action: JSONObject, target: JSONObject?): String {
        if (Policy.killSwitchOn(this)) {
            return "Refused: master kill switch is on"
        }
        if (Policy.sessionExpired(this)) {
            return "Refused: session grant expired"
        }
        return when (val kind = action.optString("kind")) {
            "tap", "long_press" -> {
                val node = findTargetNode(target)
                val label = target?.optString("label") ?: action.optString("element_id")
                if (node != null && node.isPassword) {
                    "Refused: password field"
                } else if (kind == "tap" && node != null) {
                    val clickable = clickableSelfOrAncestor(node)
                    if (clickable != null &&
                        clickable.performAction(AccessibilityNodeInfo.ACTION_CLICK)) {
                        "Clicked \"$label\""
                    } else gestureAtTarget(target, longPress = false, label)
                } else {
                    gestureAtTarget(target, longPress = kind == "long_press", label)
                }
            }
            "tap_xy", "long_press_xy" -> {
                // M3 vision grounding: normalized 0-1000 -> pixels.
                val wm = getSystemService(WindowManager::class.java)
                val metrics = DisplayMetrics()
                @Suppress("DEPRECATION")
                wm.defaultDisplay.getRealMetrics(metrics)
                val x = action.optInt("x") / 1000f * metrics.widthPixels
                val y = action.optInt("y") / 1000f * metrics.heightPixels
                val label = action.optString("label").ifBlank { "screen point" }
                val path = Path().apply { moveTo(x, y) }
                val gesture = GestureDescription.Builder()
                    .addStroke(GestureDescription.StrokeDescription(
                        path, 0, if (kind == "long_press_xy") 600 else 60))
                    .build()
                if (dispatchGesture(gesture, null, null))
                    "${if (kind == "long_press_xy") "Long-pressed" else "Tapped"} " +
                        "\"$label\" at (${action.optInt("x")}, " +
                        "${action.optInt("y")}) via vision"
                else "Vision gesture dispatch failed for \"$label\""
            }
            "type" -> {
                val node = findTargetNode(target)
                val text = action.optString("text")
                when {
                    node == null -> "Type failed: element not found"
                    node.isPassword -> "Refused: never type into password fields"
                    SECRET_FIELD_RE.containsMatchIn(
                        target?.optString("label") ?: "") ->
                        "Refused: secret-entry field (OTP/PIN/card) — " +
                            "the user enters secrets, not the agent"
                    !node.isEditable -> "Type failed: element not editable"
                    else -> {
                        node.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
                        val args = Bundle().apply {
                            putCharSequence(
                                AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text)
                        }
                        if (node.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args))
                            "Typed into \"${target?.optString("label")}\""
                        else "Type failed: ACTION_SET_TEXT rejected"
                    }
                }
            }
            "open_app" -> openApp(action.optString("app"))
            "swipe" -> swipe(action.optString("direction"), target)
            "scroll" -> scroll(action.optString("direction"), target)
            "back" -> if (goBack()) "Back" else "Back failed"
            "home" -> if (goHome()) "Home" else "Home failed"
            "wait" -> { Thread.sleep(action.optLong("wait_ms", 500)); "Waited" }
            else -> "Unknown action kind: $kind"
        }
    }

    private fun findTargetNode(target: JSONObject?): AccessibilityNodeInfo? {
        val root = rootInActiveWindow ?: return null
        val bounds = target?.optJSONArray("bounds") ?: return null
        val label = target.optString("label")
        val cx = (bounds.optInt(0) + bounds.optInt(2)) / 2
        val cy = (bounds.optInt(1) + bounds.optInt(3)) / 2
        var best: AccessibilityNodeInfo? = null
        var bestScore = -1
        fun walk(node: AccessibilityNodeInfo) {
            if (node.packageName?.toString() != packageName) {
                val r = Rect().also { node.getBoundsInScreen(it) }
                if (r.contains(cx, cy)) {
                    var score = 1
                    val text = if (node.isPassword) "[password field]"
                        else node.text?.toString()?.trim()
                            ?: node.contentDescription?.toString()?.trim() ?: ""
                    if (text == label) score += 4
                    if (r.left == bounds.optInt(0) && r.top == bounds.optInt(1)) score += 2
                    if (node.isClickable || node.isEditable) score += 1
                    // Prefer the smallest containing node at equal score.
                    if (score > bestScore ||
                        (score == bestScore && best != null && area(node) < area(best!!))) {
                        best = node; bestScore = score
                    }
                }
            }
            for (i in 0 until node.childCount) node.getChild(i)?.let { walk(it) }
        }
        walk(root)
        return best
    }

    private fun gestureAtTarget(target: JSONObject?, longPress: Boolean, label: String): String {
        val bounds = target?.optJSONArray("bounds")
            ?: return "Tap failed: no target bounds"
        val cx = ((bounds.optInt(0) + bounds.optInt(2)) / 2).toFloat()
        val cy = ((bounds.optInt(1) + bounds.optInt(3)) / 2).toFloat()
        val path = Path().apply { moveTo(cx, cy) }
        val gesture = GestureDescription.Builder()
            .addStroke(GestureDescription.StrokeDescription(
                path, 0, if (longPress) 600 else 60))
            .build()
        return if (dispatchGesture(gesture, null, null))
            "${if (longPress) "Long-pressed" else "Tapped"} \"$label\" via gesture"
        else "Gesture dispatch failed for \"$label\""
    }

    private fun swipe(direction: String, target: JSONObject?): String {
        val metrics = resources.displayMetrics
        val w = metrics.widthPixels.toFloat(); val h = metrics.heightPixels.toFloat()
        val bounds = target?.optJSONArray("bounds")
        val cx = bounds?.let { (it.optInt(0) + it.optInt(2)) / 2f } ?: w / 2
        val cy = bounds?.let { (it.optInt(1) + it.optInt(3)) / 2f } ?: h / 2
        val dx = w * 0.35f; val dy = h * 0.35f
        val (x1, y1, x2, y2) = when (direction) {
            "up" -> listOf(cx, cy + dy / 2, cx, cy - dy / 2)
            "down" -> listOf(cx, cy - dy / 2, cx, cy + dy / 2)
            "left" -> listOf(cx + dx / 2, cy, cx - dx / 2, cy)
            else -> listOf(cx - dx / 2, cy, cx + dx / 2, cy)
        }
        val path = Path().apply { moveTo(x1, y1); lineTo(x2, y2) }
        val gesture = GestureDescription.Builder()
            .addStroke(GestureDescription.StrokeDescription(path, 0, 300))
            .build()
        return if (dispatchGesture(gesture, null, null)) "Swiped $direction"
        else "Swipe failed"
    }

    private fun scroll(direction: String, target: JSONObject?): String {
        val node = findTargetNode(target)
        if (node != null) {
            val actionId = if (direction == "down" || direction == "right")
                AccessibilityNodeInfo.ACTION_SCROLL_FORWARD
            else AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD
            var cur: AccessibilityNodeInfo? = node
            while (cur != null) {
                if (cur.isScrollable && cur.performAction(actionId))
                    return "Scrolled $direction"
                cur = cur.parent
            }
        }
        // Fallback: swipe opposite the scroll direction.
        val swipeDir = when (direction) {
            "down" -> "up"; "up" -> "down"; "right" -> "left"; else -> "right"
        }
        return swipe(swipeDir, target)
    }

    /** Open by package name, or by launcher label (e.g. "Clock"). */
    fun openApp(nameOrPackage: String): String {
        if (Policy.killSwitchOn(this)) {
            return "Refused: master kill switch is on"
        }
        val pm = packageManager
        var launch: Intent? = pm.getLaunchIntentForPackage(nameOrPackage)
        if (launch == null) {
            val query = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
            val matches = pm.queryIntentActivities(query, PackageManager.MATCH_ALL)
            val match = matches.firstOrNull {
                it.loadLabel(pm).toString().equals(nameOrPackage, ignoreCase = true)
            } ?: matches.firstOrNull {
                it.loadLabel(pm).toString().contains(nameOrPackage, ignoreCase = true)
            }
            if (match != null) {
                launch = pm.getLaunchIntentForPackage(match.activityInfo.packageName)
            }
        }
        if (launch == null) return "No app found for \"$nameOrPackage\""
        launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        startActivity(launch)
        return "Opened $nameOrPackage"
    }

    init {
        // Referenced so the API-level story is explicit: dispatchGesture is
        // API 24+, everything here is safe at minSdk 29.
        check(Build.VERSION.SDK_INT >= 29)
    }
}
