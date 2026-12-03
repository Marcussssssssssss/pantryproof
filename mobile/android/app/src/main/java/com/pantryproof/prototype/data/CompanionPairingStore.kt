package com.pantryproof.prototype.data

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import com.pantryproof.prototype.data.T09ProcessingConfig.Connection
import com.pantryproof.prototype.data.T09ProcessingConfig.Pairing
import java.io.File
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Stores one companion pairing on this installation, outside Android backups. */
internal class CompanionPairingStore(context: Context) {
    private val file = AtomicFile(File(context.noBackupFilesDir, "companion-pairing"))

    fun read(): Pairing? = runCatching {
        val encrypted = file.openRead().use {
            require(it.channel.size() <= MAX_BYTES)
            it.readBytes()
        }
        require(encrypted.size in (IV_BYTES + 1)..MAX_BYTES)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, checkNotNull(keyStore().getKey(KEY_ALIAS, null)),
            GCMParameterSpec(128, encrypted, 0, IV_BYTES))
        val plain = cipher.doFinal(encrypted, IV_BYTES, encrypted.size - IV_BYTES)
        try {
            val (connection, settings) = plain.toString(Charsets.UTF_8).split('\n', limit = 2)
            Pairing.parse(settings)?.use(Connection.valueOf(connection))
        } finally {
            plain.fill(0)
        }
    }.getOrNull()

    fun save(pairing: Pairing): Boolean = runCatching {
        val store = keyStore()
        val key = (store.getKey(KEY_ALIAS, null) as? SecretKey) ?: KeyGenerator.getInstance(
            KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE,
        ).apply {
            init(KeyGenParameterSpec.Builder(KEY_ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build())
        }.generateKey()
        val cipher = Cipher.getInstance(TRANSFORMATION).apply { init(Cipher.ENCRYPT_MODE, key) }
        check(cipher.iv.size == IV_BYTES)
        val plain = "${pairing.active.name}\n${pairing.encode()}".toByteArray(Charsets.UTF_8)
        val encrypted = try { cipher.doFinal(plain) } finally { plain.fill(0) }
        val output = file.startWrite()
        try {
            output.write(cipher.iv)
            output.write(encrypted)
            file.finishWrite(output)
        } catch (error: Exception) {
            file.failWrite(output)
            throw error
        }
    }.isSuccess

    fun forget(): Boolean = runCatching {
        keyStore().deleteEntry(KEY_ALIAS)
        file.delete()
    }.isSuccess

    private fun keyStore() = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }

    private companion object {
        const val KEY_ALIAS = "PantryProof.CompanionPairing"
        const val ANDROID_KEYSTORE = "AndroidKeyStore"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_BYTES = 12
        const val MAX_BYTES = 512
    }
}
