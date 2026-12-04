package com.vidya.gini

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class UpdateManagerTest {
    @Test
    fun semverComparison_handlesUpgradesAndSameVersion() {
        assertTrue(UpdateManager.isNewerVersion("1.0.0", "1.0.1"))
        assertTrue(UpdateManager.isNewerVersion("1.0.0", "v1.1.0"))
        assertTrue(UpdateManager.isNewerVersion("1.9.9", "2.0.0"))
        assertFalse(UpdateManager.isNewerVersion("1.0.0", "1.0.0"))
        assertFalse(UpdateManager.isNewerVersion("1.2.0", "1.1.9"))
    }

    @Test
    fun checksumsParserAndSha256_detectMismatch() {
        val sample = """
            # Release checksums
            e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  GINI-Android-v1.0.0.apk
        """.trimIndent()
        val parsed = UpdateManager.parseChecksums(sample)
        assertEquals(
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            parsed["GINI-Android-v1.0.0.apk"],
        )

        val tmp = File.createTempFile("gini_apk_test", ".apk")
        try {
            tmp.writeText("fake-apk-bytes")
            val valid = UpdateManager.sha256Hex(tmp)
            assertTrue(UpdateManager.verifyFileSha256(tmp, valid))
            assertFalse(UpdateManager.verifyFileSha256(tmp, "0".repeat(64)))
        } finally {
            tmp.delete()
        }
    }
}
