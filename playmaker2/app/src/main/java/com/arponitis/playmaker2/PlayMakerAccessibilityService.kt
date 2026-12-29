package com.arponitis.playmaker2

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.graphics.Path
import android.graphics.Rect
import android.os.Build
import android.util.Log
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
 * No model, no network. The static [instance] is set on connect so the
 * activity / overlay (same process) can call in directly; M1 will replace
 * this with a proper command channel from the brain.
 */
class PlayMakerAccessibilityService : AccessibilityService() {

    companion object {
        private const val TAG = "PlayMaker2.A11y"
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

    override fun onInterrupt() { /* required override; nothing to interrupt in M0 */ }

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
        Log.i(TAG, "UI tree for ${root.packageName}:\n$pretty")
        val file = File(filesDir, "tree-latest.json")
        file.writeText(pretty)
        // Also keep a timestamped copy for trace/eval work later.
        File(filesDir, "tree-${System.currentTimeMillis()}.json").writeText(pretty)
        return "Tree dumped: ${countNodes(root)} nodes -> ${file.absolutePath}"
    }

    private fun countNodes(node: AccessibilityNodeInfo): Int {
        var n = 1
        for (i in 0 until node.childCount) node.getChild(i)?.let { n += countNodes(it) }
        return n
    }

    private fun nodeToJson(node: AccessibilityNodeInfo, depth: Int): JSONObject {
        val bounds = Rect().also { node.getBoundsInScreen(it) }
        val obj = JSONObject()
            .put("text", node.text?.toString() ?: JSONObject.NULL)
            .put("contentDescription", node.contentDescription?.toString() ?: JSONObject.NULL)
            .put("className", node.className?.toString() ?: JSONObject.NULL)
            .put("packageName", node.packageName?.toString() ?: JSONObject.NULL)
            .put("viewId", node.viewIdResourceName ?: JSONObject.NULL)
            .put("bounds", JSONArray(listOf(bounds.left, bounds.top, bounds.right, bounds.bottom)))
            .put("clickable", node.isClickable)
            .put("editable", node.isEditable)
            .put("enabled", node.isEnabled)
            .put("visible", node.isVisibleToUser)
            // Never serialize password contents, even in a debug dump.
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
        val path = Path().apply { moveTo(x, y) }
        val gesture = GestureDescription.Builder()
            .addStroke(GestureDescription.StrokeDescription(path, 0, 60))
            .build()
        return dispatchGesture(gesture, null, null)
    }

    fun goHome(): Boolean = performGlobalAction(GLOBAL_ACTION_HOME)
    fun goBack(): Boolean = performGlobalAction(GLOBAL_ACTION_BACK)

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

    init {
        // Referenced so the API-level story is explicit: dispatchGesture is
        // API 24+, everything here is safe at minSdk 29.
        check(Build.VERSION.SDK_INT >= 29)
    }
}
