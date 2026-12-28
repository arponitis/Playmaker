package com.arponitis.playmaker2

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.util.DisplayMetrics
import android.view.WindowManager
import java.io.File
import java.io.FileOutputStream

/**
 * MediaProjection consent + one-shot screenshot.
 *
 * Android 14+ quirks that shape this code:
 *  - A foreground service of type mediaProjection must be running BEFORE
 *    createVirtualDisplay(), or it throws SecurityException.
 *  - Each consent token can create a VirtualDisplay only once, so every
 *    screenshot needs fresh consent. We therefore capture once and stop
 *    the projection immediately.
 *  - The user can also choose to share a single app instead of the whole
 *    screen; the resulting frame is whatever they picked.
 */
object Screenshotter {
    private var resultCode: Int = Activity.RESULT_CANCELED
    private var resultData: Intent? = null

    val hasConsent: Boolean get() = resultCode == Activity.RESULT_OK && resultData != null

    fun storeConsent(code: Int, data: Intent?) {
        resultCode = code
        resultData = data
    }

    fun clearConsent() {
        resultCode = Activity.RESULT_CANCELED
        resultData = null
    }

    /**
     * Capture one frame to filesDir/screenshot-latest.png.
     * [promoteToMediaProjectionFgs] must start/upgrade the foreground
     * service to the mediaProjection type before we create the display.
     * Callback receives a human-readable result line (main thread).
     */
    fun captureOnce(
        context: Context,
        promoteToMediaProjectionFgs: () -> Unit,
        callback: (String) -> Unit
    ) {
        if (!hasConsent) {
            callback("No MediaProjection consent yet — tap \"Grant screen capture\" first")
            return
        }
        val manager = context.getSystemService(MediaProjectionManager::class.java)
        val projection: MediaProjection = try {
            promoteToMediaProjectionFgs()
            manager.getMediaProjection(resultCode, resultData!!)
        } catch (e: Exception) {
            clearConsent()
            callback("MediaProjection failed: ${e.message}")
            return
        }
        // Token is single-use on Android 14+; don't keep it around.
        clearConsent()

        val wm = context.getSystemService(WindowManager::class.java)
        val metrics = DisplayMetrics()
        @Suppress("DEPRECATION")
        wm.defaultDisplay.getRealMetrics(metrics)
        val width = metrics.widthPixels
        val height = metrics.heightPixels
        val density = metrics.densityDpi

        val reader = ImageReader.newInstance(width, height, PixelFormat.RGBA_8888, 2)
        var display: VirtualDisplay? = null
        var done = false

        fun finish(message: String) {
            if (done) return
            done = true
            try { display?.release() } catch (_: Exception) {}
            try { reader.close() } catch (_: Exception) {}
            try { projection.stop() } catch (_: Exception) {}
            Handler(Looper.getMainLooper()).post { callback(message) }
        }

        projection.registerCallback(object : MediaProjection.Callback() {
            override fun onStop() { /* user/system revoked; frame may never arrive */ }
        }, Handler(Looper.getMainLooper()))

        reader.setOnImageAvailableListener({ r ->
            val image = r.acquireLatestImage() ?: return@setOnImageAvailableListener
            try {
                val plane = image.planes[0]
                val rowPadding = plane.rowStride - plane.pixelStride * width
                val bitmap = Bitmap.createBitmap(
                    width + rowPadding / plane.pixelStride, height, Bitmap.Config.ARGB_8888
                )
                bitmap.copyPixelsFromBuffer(plane.buffer)
                val cropped = Bitmap.createBitmap(bitmap, 0, 0, width, height)
                val file = File(context.filesDir, "screenshot-latest.png")
                FileOutputStream(file).use { cropped.compress(Bitmap.CompressFormat.PNG, 100, it) }
                finish("Screenshot saved: ${file.absolutePath} (${width}x$height)")
            } catch (e: Exception) {
                finish("Screenshot failed: ${e.message}")
            } finally {
                image.close()
            }
        }, Handler(Looper.getMainLooper()))

        display = projection.createVirtualDisplay(
            "PlayMaker2Capture", width, height, density,
            DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
            reader.surface, null, Handler(Looper.getMainLooper())
        )
        // Safety net so we never leak a live projection.
        Handler(Looper.getMainLooper()).postDelayed(
            { finish("Screenshot timed out (no frame received)") }, 5_000
        )
        if (Build.VERSION.SDK_INT < 34) {
            // Pre-14 tokens were reusable; we still stop after one frame to
            // keep behavior identical across versions.
        }
    }
}
