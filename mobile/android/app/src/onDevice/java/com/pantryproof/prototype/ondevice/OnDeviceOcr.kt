package com.pantryproof.prototype.ondevice

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import ai.onnxruntime.TensorInfo
import android.content.Context
import android.graphics.Bitmap
import org.json.JSONArray
import org.json.JSONObject
import org.opencv.android.OpenCVLoader
import org.opencv.core.Core
import org.opencv.core.CvType
import org.opencv.core.Mat
import org.opencv.core.MatOfPoint
import org.opencv.core.MatOfPoint2f
import org.opencv.core.Point
import org.opencv.core.Rect
import org.opencv.core.Scalar
import org.opencv.core.Size
import org.opencv.imgproc.Imgproc
import java.io.FileInputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import java.nio.channels.FileChannel
import java.util.concurrent.CancellationException
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.acos
import kotlin.math.atan2
import kotlin.math.ceil
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.round
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * PP-OCRv6 Medium via ONNX Runtime CPU. Image operations follow the pinned PaddleX OCR
 * pipeline, including the pipeline's detector settings and the model's CTC label order.
 */
internal class OnDeviceOcr(context: Context) : AutoCloseable {
    private val assets = context.applicationContext.assets
    private val environment = OrtEnvironment.getEnvironment()
    private val characters = assets.open("ocr/characters.json").bufferedReader(Charsets.UTF_8).use { stream ->
        val dictionary = JSONArray(stream.readText())
        List(dictionary.length() + 2) { index ->
            when (index) {
                0 -> ""
                dictionary.length() + 1 -> " "
                else -> dictionary.getString(index - 1)
            }
        }
    }
    private val detector: OrtSession
    private val recognizer: OrtSession
    private var closed = false

    init {
        check(OpenCVLoader.initLocal()) { "OCR image operations unavailable" }
        OrtSession.SessionOptions().use { options ->
            options.setIntraOpNumThreads(2)
            options.setInterOpNumThreads(1)
            detector = openModel("ocr/detector.onnx", options)
            recognizer = try {
                openModel("ocr/recognizer.onnx", options)
            } catch (error: Throwable) {
                detector.close()
                throw error
            }
        }
    }

    private fun openModel(path: String, options: OrtSession.SessionOptions): OrtSession {
        return assets.openFd(path).use { asset ->
            FileInputStream(asset.fileDescriptor).channel.use { file ->
                val model = file.map(FileChannel.MapMode.READ_ONLY, asset.startOffset, asset.length)
                environment.createSession(model, options)
            }
        }
    }

    @Synchronized
    fun recognize(bitmap: Bitmap, isCancelled: () -> Boolean = { false }): String {
        check(!closed)
        val checkpoint = {
            if (isCancelled() || Thread.currentThread().isInterrupted) throw CancellationException()
        }
        checkpoint()
        return bitmap.toBgr().useMat { image ->
            val boxes = detect(image, checkpoint)
            require(boxes.size <= MAX_REGIONS) { "OCR output exceeds the receipt region limit" }
            val texts = JSONArray()
            val scores = JSONArray()
            val polygons = JSONArray()
            for (box in boxes) {
                checkpoint()
                crop(image, box).useMat { textImage ->
                    if (!textImage.empty()) {
                        val (text, score) = decode(textImage, checkpoint)
                        texts.put(text)
                        scores.put(score)
                        polygons.put(JSONArray(box.map { JSONArray(listOf(it.x.toInt(), it.y.toInt())) }))
                    }
                }
            }
            checkpoint()
            JSONObject()
                .put("rec_texts", texts)
                .put("rec_scores", scores)
                .put("rec_polys", polygons)
                .toString()
        }
    }

    @Synchronized
    override fun close() {
        if (closed) return
        closed = true
        try {
            recognizer.close()
        } finally {
            detector.close()
        }
    }

    private fun detect(image: Mat, checkpoint: () -> Unit): List<List<Point>> {
        val scale = max(1.0, DET_MIN_SIDE / min(image.rows(), image.cols()).toDouble())
        val scaledHeight = (image.rows() * scale).toInt()
        val scaledWidth = (image.cols() * scale).toInt()
        val limit = min(1.0, DET_MAX_SIDE / max(scaledHeight, scaledWidth).toDouble())
        val height = roundToStride((scaledHeight * limit).toInt())
        val width = roundToStride((scaledWidth * limit).toInt())
        return Mat().useMat { resized ->
            Imgproc.resize(image, resized, Size(width.toDouble(), height.toDouble()))
            val input = planar(resized, width, DET_CHANNELS)
            infer(detector, input, height, width, checkpoint) { output ->
                val info = output.info as TensorInfo
                val shape = info.shape
                check(shape.size == 4 && shape[0] == 1L && shape[1] == 1L &&
                    shape[2] == height.toLong() && shape[3] == width.toLong()) { "Unexpected detector geometry" }
                val scores = FloatArray(width * height)
                output.floatBuffer.get(scores)
                check(scores.all { it.isFinite() }) { "Invalid detector scores" }
                detectionBoxes(scores, width, height, image.cols(), image.rows(), checkpoint)
            }
        }
    }

    private fun decode(image: Mat, checkpoint: () -> Unit): Pair<String, Double> {
        val aspect = image.cols().toDouble() / image.rows()
        val width = (REC_HEIGHT * max(REC_BASE_WIDTH.toDouble() / REC_HEIGHT, aspect)).toInt()
            .coerceIn(REC_BASE_WIDTH, REC_MAX_WIDTH)
        val imageWidth = min(width, ceil(REC_HEIGHT * aspect).toInt())
        return Mat().useMat { resized ->
            Imgproc.resize(image, resized, Size(imageWidth.toDouble(), REC_HEIGHT.toDouble()))
            val input = planar(resized, width, REC_CHANNELS)
            infer(recognizer, input, REC_HEIGHT, width, checkpoint) { output ->
                val shape = (output.info as TensorInfo).shape
                check(shape.size == 3 && shape[0] == 1L && shape[2] == characters.size.toLong()) {
                    "Unexpected recognizer vocabulary"
                }
                val values = output.floatBuffer
                val text = StringBuilder()
                var previous = -1
                var count = 0
                var sum = 0.0
                repeat(shape[1].toInt()) {
                    var winner = 0
                    var confidence = values.get()
                    for (index in 1 until characters.size) {
                        val score = values.get()
                        if (score > confidence) {
                            winner = index
                            confidence = score
                        }
                    }
                    check(confidence in 0f..1f) { "Invalid recognizer score" }
                    if (winner != previous && winner != 0) {
                        text.append(characters[winner])
                        sum += confidence
                        count++
                    }
                    previous = winner
                }
                text.toString() to if (count == 0) 0.0 else sum / count
            }
        }
    }

    private inline fun <T> infer(
        session: OrtSession,
        input: FloatBuffer,
        height: Int,
        width: Int,
        checkpoint: () -> Unit,
        process: (OnnxTensor) -> T,
    ): T {
        checkpoint()
        val shape = longArrayOf(1, 3, height.toLong(), width.toLong())
        return OnnxTensor.createTensor(environment, input, shape).use { tensor ->
            session.run(mapOf(session.inputNames.single() to tensor)).use { result ->
                checkpoint()
                process(result[0] as OnnxTensor)
            }
        }
    }

    private companion object {
        const val DET_MIN_SIDE = 64
        const val DET_MAX_SIDE = 4000
        const val REC_HEIGHT = 48
        const val REC_BASE_WIDTH = 320
        const val REC_MAX_WIDTH = 3200
        const val MAX_REGIONS = 128
        val DET_MEAN = doubleArrayOf(0.485, 0.456, 0.406)
        val DET_STD = doubleArrayOf(0.229, 0.224, 0.225)
        val DET_CHANNELS = Array(3) { channel ->
            val scale = (1.0 / 255.0 / DET_STD[channel]).toFloat()
            val offset = (-DET_MEAN[channel] / DET_STD[channel]).toFloat()
            FloatArray(256) { it * scale + offset }
        }
        val REC_CHANNELS = Array(3) { FloatArray(256) { (it / 255f - 0.5f) / 0.5f } }
    }
}

private fun roundToStride(value: Int): Int = max(32, round(value / 32.0).toInt() * 32)

private inline fun <M : Mat, T> M.useMat(block: (M) -> T): T {
    return try {
        block(this)
    } finally {
        release()
    }
}

private fun Bitmap.toBgr(): Mat {
    val pixels = IntArray(width * height)
    getPixels(pixels, 0, width, 0, 0, width, height)
    val bgr = ByteArray(pixels.size * 3)
    for ((index, pixel) in pixels.withIndex()) {
        val alpha = pixel ushr 24
        for (channel in 0..2) {
            val input = (pixel ushr (channel * 8)) and 255
            bgr[index * 3 + channel] = ((input * alpha + 255 * (255 - alpha) + 127) / 255).toByte()
        }
    }
    return Mat(height, width, CvType.CV_8UC3).apply { put(0, 0, bgr) }
}

private fun planar(image: Mat, outputWidth: Int, channels: Array<FloatArray>): FloatBuffer {
    val sourceWidth = image.cols()
    val height = image.rows()
    val samples = ByteArray(sourceWidth * height * 3)
    image.get(0, 0, samples)
    val input = ByteBuffer.allocateDirect(outputWidth * height * 3 * Float.SIZE_BYTES)
        .order(ByteOrder.nativeOrder())
        .asFloatBuffer()
    for (channel in 0..2) {
        val plane = channel * outputWidth * height
        for (row in 0 until height) {
            val inputRow = row * sourceWidth * 3 + channel
            val outputRow = plane + row * outputWidth
            for (column in 0 until sourceWidth) {
                val value = samples[inputRow + column * 3].toInt() and 255
                input.put(outputRow + column, channels[channel][value])
            }
        }
    }
    return input
}

private fun detectionBoxes(
    scores: FloatArray,
    width: Int,
    height: Int,
    imageWidth: Int,
    imageHeight: Int,
    checkpoint: () -> Unit,
): List<List<Point>> {
    val maskPixels = ByteArray(scores.size) { index -> if (scores[index] > 0.3f) 255.toByte() else 0 }
    return Mat(height, width, CvType.CV_8UC1).useMat { mask ->
        mask.put(0, 0, maskPixels)
        Mat(height, width, CvType.CV_32FC1).useMat { probabilities ->
            probabilities.put(0, 0, scores)
            val contours = mutableListOf<MatOfPoint>()
            try {
                Mat().useMat { hierarchy ->
                    Imgproc.findContours(mask, contours, hierarchy, Imgproc.RETR_LIST, Imgproc.CHAIN_APPROX_SIMPLE)
                }
                val boxes = mutableListOf<List<Point>>()
                val scaleX = imageWidth.toFloat() / width
                val scaleY = imageHeight.toFloat() / height
                for (contour in contours.take(3000)) {
                    checkpoint()
                    val (points, side) = minimumQuad(contour.toArray().asList())
                    if (side < 3.0 || boxScore(probabilities, points) < 0.6) continue
                    val expanded = roundedOffset(points)
                    if (expanded.isEmpty()) continue
                    val (box, expandedSide) = minimumQuad(expanded)
                    if (expandedSide < 5.0) continue
                    boxes.add(box.map {
                        Point(
                            round(it.x.toFloat() * scaleX).toDouble().coerceIn(0.0, imageWidth.toDouble()),
                            round(it.y.toFloat() * scaleY).toDouble().coerceIn(0.0, imageHeight.toDouble()),
                        )
                    })
                }
                sortBoxes(boxes)
            } finally {
                contours.forEach(Mat::release)
            }
        }
    }
}

private fun minimumQuad(input: List<Point>): Pair<List<Point>, Double> {
    return MatOfPoint2f(*input.toTypedArray()).useMat { contour ->
        val rect = Imgproc.minAreaRect(contour)
        val coordinates = FloatArray(8)
        Mat().useMat { corners ->
            Imgproc.boxPoints(rect, corners)
            corners.get(0, 0, coordinates)
        }
        val points = Array(4) { Point(coordinates[it * 2].toDouble(), coordinates[it * 2 + 1].toDouble()) }
        val sorted = points.sortedBy { it.x }
        val left = if (sorted[1].y > sorted[0].y) 0 else 1
        val right = if (sorted[3].y > sorted[2].y) 2 else 3
        listOf(sorted[left], sorted[right], sorted[5 - right], sorted[1 - left]) to
            min(rect.size.width, rect.size.height)
    }
}

private fun boxScore(image: Mat, points: List<Point>): Double {
    val left = floor(points.minOf { it.x }).toInt().coerceIn(0, image.cols() - 1)
    val right = ceil(points.maxOf { it.x }).toInt().coerceIn(0, image.cols() - 1)
    val top = floor(points.minOf { it.y }).toInt().coerceIn(0, image.rows() - 1)
    val bottom = ceil(points.maxOf { it.y }).toInt().coerceIn(0, image.rows() - 1)
    val roi = Rect(left, top, right - left + 1, bottom - top + 1)
    return Mat.zeros(roi.size(), CvType.CV_8UC1).useMat { mask ->
        val vertices = points.map { Point((it.x - left).toInt().toDouble(), (it.y - top).toInt().toDouble()) }
        MatOfPoint(*vertices.toTypedArray()).useMat { contour ->
            Imgproc.fillPoly(mask, listOf(contour), Scalar(1.0))
        }
        image.submat(roi).useMat { Core.mean(it, mask).`val`[0] }
    }
}

/**
 * The DB postprocessor offsets a convex min-area rectangle with Clipper's round joins.
 * Only the hull of the returned vertices matters to the following min-area rectangle.
 */
private fun roundedOffset(points: List<Point>): List<Point> {
    val distance = MatOfPoint2f(*points.toTypedArray()).useMat { contour ->
        Imgproc.contourArea(contour) * 1.5 / Imgproc.arcLength(contour, true)
    }
    if (!distance.isFinite() || distance <= 0) return emptyList()
    val outline = points.map { Point(it.x.toInt().toDouble(), it.y.toInt().toDouble()) }.distinct()
    if (outline.size < 3) return emptyList()
    val normals = outline.indices.map { index ->
        val a = outline[index]
        val b = outline[(index + 1) % outline.size]
        val length = hypot(b.x - a.x, b.y - a.y)
        Point((b.y - a.y) / length, (a.x - b.x) / length)
    }
    val step = 2 * acos(1 - min(0.25, distance * 0.25) / distance)
    val output = ArrayList<Point>()
    fun clipperRound(value: Double): Double = if (value < 0) ceil(value - 0.5) else floor(value + 0.5)
    fun add(base: Point, normal: Point) {
        output.add(Point(clipperRound(base.x + normal.x * distance), clipperRound(base.y + normal.y * distance)))
    }
    for (index in outline.indices) {
        val base = outline[index]
        val incoming = normals[(index + normals.size - 1) % normals.size]
        val outgoing = normals[index]
        val cross = incoming.x * outgoing.y - incoming.y * outgoing.x
        val dot = incoming.x * outgoing.x + incoming.y * outgoing.y
        val turn = atan2(cross, dot)
        val steps = max(1, floor(abs(turn) / step + 0.5).toInt())
        val angle = if (turn < 0) -step else step
        for (offset in 0 until steps) {
            val rotation = angle * offset
            add(base, Point(incoming.x * cos(rotation) - incoming.y * sin(rotation),
                incoming.x * sin(rotation) + incoming.y * cos(rotation)))
        }
        add(base, outgoing)
    }
    return output
}

private fun sortBoxes(boxes: List<List<Point>>): List<List<Point>> {
    val sorted = boxes.sortedWith(compareBy({ it.first().y }, { it.first().x })).toMutableList()
    for (index in 1 until sorted.size) {
        for (current in index downTo 1) {
            val a = sorted[current - 1].first()
            val b = sorted[current].first()
            if (abs(a.y - b.y) >= 10 || b.x >= a.x) break
            val previous = sorted[current - 1]
            sorted[current - 1] = sorted[current]
            sorted[current] = previous
        }
    }
    return sorted
}

private fun crop(image: Mat, box: List<Point>): Mat {
    val (p, _) = minimumQuad(box)
    fun edge(a: Point, b: Point): Float {
        val x = a.x.toFloat() - b.x.toFloat()
        val y = a.y.toFloat() - b.y.toFloat()
        return sqrt(x * x + y * y)
    }
    val width = max(edge(p[0], p[1]), edge(p[2], p[3])).toInt()
    val height = max(edge(p[0], p[3]), edge(p[1], p[2])).toInt()
    if (width == 0 || height == 0) return Mat()
    val output = Mat()
    try {
        MatOfPoint2f(*p.toTypedArray()).useMat { source ->
            MatOfPoint2f(Point(), Point(width.toDouble(), 0.0), Point(width.toDouble(), height.toDouble()),
                Point(0.0, height.toDouble())).useMat { target ->
                Imgproc.getPerspectiveTransform(source, target).useMat { transform ->
                    Imgproc.warpPerspective(image, output, transform, Size(width.toDouble(), height.toDouble()),
                        Imgproc.INTER_CUBIC, Core.BORDER_REPLICATE)
                }
            }
        }
        if (height.toDouble() / width >= 1.5) Core.rotate(output, output, Core.ROTATE_90_COUNTERCLOCKWISE)
        return output
    } catch (error: Throwable) {
        output.release()
        throw error
    }
}
