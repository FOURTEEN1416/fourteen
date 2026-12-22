package com.fourteen.aigirlfriend.dsh

import android.content.Context
import android.os.Build
import android.system.Os
import android.system.OsConstants
import org.apache.commons.compress.archivers.tar.TarArchiveInputStream
import org.apache.commons.compress.compressors.xz.XZCompressorInputStream
import java.io.BufferedInputStream
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.nio.file.Files
import java.util.concurrent.atomic.AtomicReference
import kotlin.concurrent.thread

enum class DshEngineState { STOPPED, BOOTING, READY, FAILED }

data class DshEngineStatus(
    val state: String, val endpoint: String?, val runtimeInstalled: Boolean,
    val reason: String?, val version: String?
)

/**
 * 端侧 DSH 运行时宿主：解压 rootfs，经 PRoot 拉起 Node 运行本地 aiy-bridge（127.0.0.1:3080），
 * 健康探测通过后置 READY；进程异常退出最多自动拉起 3 次。
 */
class DshEngine(private val context: Context) {
    private val stateRef = AtomicReference(DshEngineState.STOPPED)
    @Volatile private var endpoint: String? = null
    @Volatile private var reason: String? = null
    @Volatile private var process: Process? = null
    @Volatile private var stopping = false
    @Volatile private var restarts = 0

    private val rootDir: File get() = File(context.filesDir, "dsh-runtime")
    private val rootfs: File get() = File(rootDir, "rootfs")
    private val nativeDir: File get() = File(rootDir, "native")
    private val marker: File get() = File(rootfs, ".aiy-installed")

    // 注意：当前为本地回环开发令牌（固定常量）；生产化前需替换为每实例随机密钥，协议契约不变。
    val token: String get() = "aiy-local-dev-token"
    internal val appContext: Context get() = context

    fun status(): DshEngineStatus = DshEngineStatus(
        stateRef.get().name.lowercase(), endpoint, runtimeInstalled(), reason, VERSION
    )

    fun runtimeInstalled(): Boolean = marker.isFile &&
        File(nativeDir, "libproot.so").isFile &&
        File(rootfs, "opt/node/bin/node").isFile &&
        File(rootfs, "opt/aiy-bridge/server.mjs").isFile

    /** 将 APK assets 中的 rootfs、PRoot 原生二进制与桥脚本落到 filesDir。 */
    @Synchronized
    fun installRuntime(): Boolean {
        if (runtimeInstalled()) return true
        if (Build.SUPPORTED_ABIS.none { it == "x86_64" }) {
            reason = "当前设备 ABI 非 x86_64；arm64 需另行构建 runtime"
            return false
        }
        val archive = File(context.cacheDir, "rootfs-x86_64.tar.xz")
        return try {
            stateRef.set(DshEngineState.BOOTING); reason = "正在解压 runtime..."
            rootfs.deleteRecursively(); rootfs.mkdirs(); nativeDir.mkdirs()
            context.assets.open("dsh-runtime/rootfs-x86_64.tar.xz").use { input ->
                FileOutputStream(archive).use { output -> input.copyTo(output) }
            }
            extractTarXz(archive, rootfs)
            for (name in listOf("libproot.so", "libproot-loader.so", "libtalloc.so", "libandroid-shmem.so")) {
                val dst = File(nativeDir, name)
                context.assets.open("dsh-runtime/bin/$name").use { input ->
                    FileOutputStream(dst).use { output -> input.copyTo(output) }
                }
                dst.setExecutable(true, false)
            }
            val bridge = File(rootfs, "opt/aiy-bridge/server.mjs")
            bridge.parentFile?.mkdirs()
            context.assets.open("aiy-bridge.mjs").use { input ->
                FileOutputStream(bridge).use { output -> input.copyTo(output) }
            }
            File(rootfs, "root/workspace").mkdirs(); File(rootfs, "tmp").mkdirs(); File(rootfs, "root/.l2s").mkdirs()
            marker.writeText("installed\n"); archive.delete()
            stateRef.set(DshEngineState.STOPPED); reason = null
            true
        } catch (e: Exception) {
            archive.delete()
            stateRef.set(DshEngineState.FAILED)
            reason = "runtime 解压失败: ${e.javaClass.simpleName}: ${e.message}"
            false
        }
    }

    private fun extractTarXz(archive: File, target: File) {
        val root = target.canonicalFile
        FileInputStream(archive).use { fis ->
            BufferedInputStream(fis).use { bis ->
                XZCompressorInputStream(bis, true).use { xz ->
                    TarArchiveInputStream(xz).use { tar ->
                        var entry = tar.nextEntry
                        while (entry != null) {
                            val name = entry.name.trimStart('/').trimEnd('/')
                            val parts = name.split('/')
                            if (name.isNotEmpty() && !name.contains("..") && !name.contains('\\')) {
                                val out = File(root, name)
                                val canonicalRoot = root.path + File.separator
                                if (!out.canonicalPath.startsWith(canonicalRoot)) throw IllegalStateException("unsafe tar entry: $name")
                                when {
                                    entry.isDirectory -> out.mkdirs()
                                    entry.isSymbolicLink -> {
                                        val link = entry.linkName
                                        if (link.startsWith('/') || link.contains("..") || link.contains('\\')) {
                                            throw IllegalStateException("unsafe symlink: $name -> $link")
                                        }
                                        out.parentFile?.mkdirs()
                                        runCatching { Files.deleteIfExists(out.toPath()) }
                                        Files.createSymbolicLink(out.toPath(), File(link).toPath())
                                    }
                                    entry.isFile -> {
                                        out.parentFile?.mkdirs()
                                        FileOutputStream(out).use { os -> tar.copyTo(os) }
                                        if ((entry.mode and 0b001_000_000) != 0 || (entry.mode and 0b000_001_000) != 0) out.setExecutable(true, false)
                                    }
                                }
                            }
                            entry = tar.nextEntry
                        }
                    }
                }
            }
        }
    }

    @Synchronized
    fun start(): DshEngineStatus {
        if (stateRef.get() == DshEngineState.READY && process?.isAlive == true) return status()
        if (!runtimeInstalled()) {
            stateRef.set(DshEngineState.FAILED)
            reason = if (marker.isFile) "runtime 文件不完整，请重新 installRuntime" else "runtime 未安装（先调用 installRuntime）"
            return status()
        }
        stopping = false
        stateRef.set(DshEngineState.BOOTING); reason = null
        launchProcess()
        return status()
    }

    private fun launchProcess() {
        // 先销毁上一代进程，避免 proot / Node 进程叠加残留。
        process?.let { runCatching { if (it.isAlive) it.destroyForcibly() } }
        try {
            val tmp = File(context.cacheDir, "dsh-proot-tmp").apply { mkdirs() }
            File(rootfs, "tmp").mkdirs(); File(rootfs, "root/.l2s").mkdirs()
            val argv = mutableListOf(
                File(nativeDir, "libproot.so").path,
                "--kill-on-exit", "--link2symlink", "--sysvipc", "-L", "-0",
                "--rootfs=${rootfs.path}", "--cwd=/root",
                "-b", "/dev", "-b", "/dev/urandom:/dev/random", "-b", "/proc", "-b", "/proc/self/fd:/dev/fd",
                "-b", "/sys", "-b", "${rootfs.path}/var/lib/dsh-app/empty:/sys/fs/selinux",
                "-b", "${rootfs.path}/var/lib/dsh-app/shm:/dev/shm", "-b", "/system", "-b", "/apex",
                "/usr/bin/env", "-i",
                "HOME=/root", "USER=root", "LOGNAME=root", "SHELL=/bin/sh",
                "PATH=/opt/node/bin:/usr/local/bin:/usr/bin:/bin", "LANG=C.UTF-8", "TERM=xterm-256color",
                "TMPDIR=/tmp", "DSH_HOME=/root/.dsh", "AIY_WORKSPACE=/root/workspace",
                "AIY_PORT=3080", "DSH_ENGINE_TOKEN=$token",
                "/opt/node/bin/node", "/opt/aiy-bridge/server.mjs"
            )
            val pb = ProcessBuilder(argv).directory(context.filesDir)
            val env = pb.environment(); env.clear()
            env["PATH"] = "/system/bin:/system/xbin"
            env["HOME"] = context.filesDir.absolutePath
            env["TMPDIR"] = tmp.absolutePath
            env["PROOT_LOADER"] = File(nativeDir, "libproot-loader.so").path
            env["PROOT_TMP_DIR"] = tmp.absolutePath
            env["PROOT_L2S_DIR"] = File(rootfs, "root/.l2s").path
            env["LD_LIBRARY_PATH"] = nativeDir.path
            val p = pb.start(); process = p
            pump(p, "dsh-stdout", android.util.Log.INFO)
            pump(p, "dsh-stderr", android.util.Log.WARN)
            thread(name = "dsh-watch", isDaemon = true) {
                val ok = waitHealthy(60_000)
                if (ok && process === p) {
                    endpoint = "http://127.0.0.1:3080"
                    stateRef.set(DshEngineState.READY); restarts = 0
                }
                val code = runCatching { p.waitFor() }.getOrDefault(-1)
                if (stopping || process !== p) return@thread
                stateRef.set(DshEngineState.FAILED)
                reason = if (ok) "engine 进程退出 code=$code" else "健康检查超时（/aiy/health 无响应）"
                if (restarts < 3) {
                    restarts += 1; Thread.sleep(1500)
                    if (!stopping) launchProcess()
                }
            }
        } catch (e: Exception) {
            stateRef.set(DshEngineState.FAILED)
            reason = "启动失败: ${e.javaClass.simpleName}: ${e.message}"
        }
    }

    private fun pump(p: Process, tag: String, level: Int) = thread(name = tag, isDaemon = true) {
        runCatching {
            val stream = if (level == android.util.Log.INFO) p.inputStream else p.errorStream
            stream.bufferedReader().forEachLine { android.util.Log.println(level, "DshEngine", it) }
        }
    }

    private fun waitHealthy(timeoutMs: Long): Boolean {
        val deadline = System.currentTimeMillis() + timeoutMs
        while (System.currentTimeMillis() < deadline && !stopping) {
            if (process?.isAlive != true) return false
            var conn: HttpURLConnection? = null
            try {
                conn = URL("http://127.0.0.1:3080/aiy/health").openConnection() as HttpURLConnection
                conn.connectTimeout = 500; conn.readTimeout = 800
                if (conn.responseCode == 200) return true
            } catch (_: Exception) {
            } finally { conn?.disconnect() }
            Thread.sleep(250)
        }
        return false
    }

    @Synchronized
    fun stop(): DshEngineStatus {
        stopping = true
        stateRef.set(DshEngineState.STOPPED); endpoint = null; reason = "stopped by host"
        process?.let { p ->
            runCatching {
                File(rootfs, "tmp/aiy-bridge.pid").takeIf { it.isFile }?.readText()?.trim()
                    ?.toIntOrNull()?.let { Os.kill(it, OsConstants.SIGTERM) }
            }
            runCatching { p.destroyForcibly() }; runCatching { p.waitFor() }
        }
        process = null
        return status()
    }

    companion object {
        const val VERSION = "0.2.0-r17-dsh0.3.0-rc.2"
    }
}
