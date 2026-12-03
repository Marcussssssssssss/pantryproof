package com.pantryproof.prototype.contract.scoring.v2

import com.fasterxml.jackson.core.JsonFactory
import com.fasterxml.jackson.core.JsonParser
import com.fasterxml.jackson.core.JsonToken
import com.fasterxml.jackson.core.StreamReadFeature
import java.math.BigDecimal
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/**
 * Synthetic, test-local JVM conformance checks for the SCORING-02C wire rules.
 *
 * This is deliberately not a production scoring codec. It neither resolves nor
 * executes a scorer, and it does not authenticate a structural READY record.
 */
class ScoringV2SharedFixtureConformanceTest {
    @Test
    fun sharedFixtureHashSchemaStatesAndDeclaredLimitationsConform() {
        val raw = fixtureBytes()
        assertEquals(FIXTURE_SHA256, sha256(raw))

        val root = parseJson(raw).asObject("fixture")
        requireExactKeys(root, TOP_LEVEL_KEYS, "fixture")
        assertEquals("scoring-contract-v2-synthetic-v1", root.string("fixture_version"))
        assertEquals("pantryproof.scoring-evidence", root.string("schema_id"))
        assertEquals(2L, root.integer("schema_version"))
        assertEquals("scoring-record-v2", root.string("record_version"))
        assertTrue(root.boolean("synthetic_only"))
        assertFalse(root.boolean("claims_operational_trust"))
        assertFalse(root.boolean("claims_empirical_validity"))

        assertEquals(
            listOf("q_o", "q_e", "a_l", "a_y", "s_r", "s_a", "s_p"),
            root.array("feature_slot_order").strings("feature_slot_order"),
        )

        val decimalCases = root.array("decimal_cases").values.mapIndexed { index, value ->
            val case = value.asObject("decimal_cases[$index]")
            requireExactKeys(case, DECIMAL_CASE_KEYS, "decimal_cases[$index]")
            case
        }
        assertEquals(5, decimalCases.size)
        decimalCases.forEach { case ->
            val action: () -> Unit = {
                validateDecimal(
                    case.string("value"),
                    case.integer("precision").toInt(),
                    case.integer("scale").toInt(),
                )
                Unit
            }
            if (case.boolean("accepted")) action() else expectViolation(action)
        }

        val valid = root.array("valid_state_examples").objects("valid_state_examples")
        assertEquals(5, valid.size)
        val scored = valid.take(4)
        assertEquals(
            ADMISSION_STATES,
            scored.map { it.string("admission_state") }.toSet(),
        )
        scored.forEach(::validateScoreExample)
        validateZeroAdmittedBypass(valid.last())

        val invalid = root.array("invalid_state_examples").objects("invalid_state_examples")
        assertEquals(3, invalid.size)
        assertEquals(setOf("REJECT"), invalid.map { it.string("expected") }.toSet())
        invalid.forEach { example ->
            when (example.string("name")) {
                "available_score_with_null_value" -> expectViolation {
                    validateScoreState("ADMITTED", example.string("score_status"), example.required("raw_score"))
                }
                "candidate_local_unavailable_not_in_closed_enum" -> expectViolation {
                    validateScoreState("ADMITTED", example.string("score_status"), example.required("raw_score"))
                }
                "zero_admitted_with_fabricated_ready" -> expectViolation {
                    validateZeroAdmittedResolver(
                        example.string("resolver_invocation"),
                        example.required("resolver_result"),
                    )
                }
                else -> fail("unexpected invalid fixture example")
            }
        }

        val notes = root.array("notes").strings("notes")
        assertTrue(notes.contains("A structural READY example does not authenticate an artifact."))

        // The approved fixture intentionally carries examples, not a complete
        // operation record or candidate-ID array. Full record/source binding is
        // therefore outside what this fixture can prove on the JVM.
        assertFalse(root.fields.containsKey("candidate_ids"))
        assertFalse(root.fields.containsKey("operation_result_id"))
    }

    @Test
    fun canonicalJsonUsesExactBytesSortedKeysAndPreservedArrayOrder() {
        val value = obj(
            "z" to arr(JBool(true), JNull, JInt(7)),
            "a" to JString("receipt"),
        )
        val expected = "{\"a\":\"receipt\",\"z\":[true,null,7]}".toByteArray(StandardCharsets.UTF_8)
        assertTrue(expected.contentEquals(canonicalBytes(value)))
        assertEquals(value, parseCanonicalJson(expected))
        assertEquals(listOf(true, false), parseCanonicalJson("[true,false]".bytes()).asArray("array").values.map { it.asBoolean("item") })

        listOf(
            byteArrayOf(0xEF.toByte(), 0xBB.toByte(), 0xBF.toByte()) + "{\"a\":1}".bytes(),
            "{\"a\": 1}".bytes(),
            "{\"a\":1.0}".bytes(),
            "{\"a\":1,\"a\":1}".bytes(),
            "{\"a\":NaN}".bytes(),
            "{\"a\":9007199254740992}".bytes(),
        ).forEach { invalid -> expectViolation { parseCanonicalJson(invalid) } }
    }

    @Test
    fun envelopeRequiresExactKeysSchemaVersionRecordTypeAndNonNullRecord() {
        val accepted = parseCanonicalJson(
            "{\"record\":{},\"record_type\":\"ScoringOperationResultV2\",\"schema_id\":\"pantryproof.scoring-evidence\",\"schema_version\":2}".bytes(),
        ).asObject("envelope")
        validateEnvelope(accepted)

        val rejected = listOf(
            "{\"record\":{},\"record_type\":\"ScoringOperationResultV2\",\"schema_id\":\"pantryproof.scoring-evidence\"}",
            "{\"record\":{},\"record_type\":\"ScoringOperationResultV2\",\"schema_id\":\"pantryproof.scoring-evidence\",\"schema_version\":2,\"unknown\":null}",
            "{\"record\":{},\"record_type\":\"ScoringOperationResultV2\",\"schema_id\":\"other\",\"schema_version\":2}",
            "{\"record\":{},\"record_type\":\"ScoringOperationResultV2\",\"schema_id\":\"pantryproof.scoring-evidence\",\"schema_version\":3}",
            "{\"record\":{},\"record_type\":\"Other\",\"schema_id\":\"pantryproof.scoring-evidence\",\"schema_version\":2}",
            "{\"record\":null,\"record_type\":\"ScoringOperationResultV2\",\"schema_id\":\"pantryproof.scoring-evidence\",\"schema_version\":2}",
        )
        rejected.forEach { text -> expectViolation { validateEnvelope(parseCanonicalJson(text.bytes()).asObject("envelope")) } }
        expectViolation {
            parseJson("{\"record\":{},\"record\":{}}".bytes())
        }
    }

    @Test
    fun decimalGrammarScalePrecisionNegativeZeroExponentAndNonfiniteConform() {
        listOf("0.0000", "0.8750", "-1.2500", "100.0000").forEach {
            assertEquals(it, validateDecimal(it, precision = 16, scale = 4).toPlainString())
        }
        assertEquals("0.0001", validateDecimal("0.0001", precision = 1, scale = 4).toPlainString())

        listOf(
            "NaN", "Infinity", "-Infinity", "8.750e-1", "+0.8750", "00.8750",
            "-0.0000", "0.875", "0.87500", "12.3400",
        ).forEach { value ->
            val precision = if (value == "12.3400") 5 else 16
            expectViolation { validateDecimal(value, precision, scale = 4) }
        }
    }

    @Test
    fun deterministicIdsUseCanonicalContentNulSeparatorAndFixedDomains() {
        val record = obj(
            "score_evidence_id" to JString("ignored-placeholder"),
            "record_version" to JString("scoring-record-v2"),
            "candidate_id" to JString("c0"),
        )
        val scoreId = deterministicContentId(
            "pantryproof.candidate-score-evidence.v2",
            record,
            "score_evidence_id",
        )
        assertEquals(EXPECTED_SCORE_ID, scoreId)

        val admissionRecord = JObject(LinkedHashMap(record.fields).also {
            it.remove("score_evidence_id")
            it["admission_id"] = JString("ignored-placeholder")
        })
        val admissionId = deterministicContentId(
            "pantryproof.pre-score-admission.v2",
            admissionRecord,
            "admission_id",
        )
        assertEquals(EXPECTED_ADMISSION_ID, admissionId)
        assertNotEquals(scoreId.substringAfterLast(':'), admissionId.substringAfterLast(':'))

        expectViolation { deterministicContentId("PantryProof.Bad", record, "score_evidence_id") }
        expectViolation { deterministicContentId("pantryproof.unversioned", record, "score_evidence_id") }
        expectViolation { deterministicContentId("pantryproof.candidate-score-evidence.v2", record, "missing_id") }
    }

    @Test
    fun candidateOrderingRuleRequiresPermanentC0FirstAndPreservesSequence() {
        validateCandidateOrder(listOf("c0", "c1", "c2"), permanentC0 = "c0")
        expectViolation { validateCandidateOrder(listOf("c1", "c0", "c2"), permanentC0 = "c0") }
        expectViolation { validateCandidateOrder(listOf("c0", "c1", "c1"), permanentC0 = "c0") }
        expectViolation { validateCandidateOrder(emptyList(), permanentC0 = "c0") }
        expectViolation { validateCandidateOrder(listOf("c0", "c1"), permanentC0 = "different") }
    }

    @Test
    fun structuralReadyNeverClaimsOperationalTrust() {
        val root = parseJson(fixtureBytes()).asObject("fixture")
        assertFalse(root.boolean("claims_operational_trust"))
        assertFalse(root.boolean("claims_empirical_validity"))
        assertTrue(
            root.array("notes").strings("notes")
                .contains("A structural READY example does not authenticate an artifact."),
        )
        expectViolation {
            validateZeroAdmittedResolver(
                "NOT_INVOKED_ZERO_ADMITTED",
                obj("state" to JString("READY")),
            )
        }
    }

    private fun validateEnvelope(envelope: JObject) {
        requireExactKeys(envelope, ENVELOPE_KEYS, "ScoringEnvelopeV2")
        require(envelope.string("schema_id") == "pantryproof.scoring-evidence")
        require(envelope.integer("schema_version") == 2L)
        require(envelope.string("record_type") == "ScoringOperationResultV2")
        envelope.required("record").asObject("record")
    }

    private fun validateScoreExample(example: JObject) {
        requireExactKeys(example, SCORE_EXAMPLE_KEYS, "score example")
        validateScoreState(
            example.string("admission_state"),
            example.string("score_status"),
            example.required("raw_score"),
        )
    }

    private fun validateScoreState(admission: String, status: String, rawScore: JValue) {
        require(admission in ADMISSION_STATES) { "closed admission state" }
        require(status in SCORE_STATES) { "closed score state" }
        if (status == "AVAILABLE") {
            require(admission == "ADMITTED")
            validateDecimal(rawScore.asString("raw_score"), precision = 16, scale = 4)
        } else {
            require(admission != "ADMITTED")
            require(rawScore === JNull) { "NOT_APPLICABLE raw_score must be null" }
        }
    }

    private fun validateZeroAdmittedBypass(example: JObject) {
        requireExactKeys(example, ZERO_BYPASS_KEYS, "zero admitted bypass")
        require(example.integer("admitted_candidate_count") == 0L)
        require(example.string("completion_state") == "COMPLETE_ZERO_ADMITTED_BYPASS")
        require(example.required("trusted_scorer_binding") === JNull)
        validateZeroAdmittedResolver(
            example.string("resolver_invocation"),
            example.required("resolver_result"),
        )
    }

    private fun validateZeroAdmittedResolver(invocation: String, resolver: JValue) {
        require(invocation == "NOT_INVOKED_ZERO_ADMITTED")
        require(resolver === JNull) { "zero-admitted bypass cannot fabricate resolver READY" }
    }

    private fun validateCandidateOrder(candidateIds: List<String>, permanentC0: String) {
        require(candidateIds.isNotEmpty())
        require(candidateIds.first() == "c0")
        require(permanentC0 == "c0")
        require(candidateIds.size == candidateIds.toSet().size)
    }

    private fun validateDecimal(value: String, precision: Int, scale: Int): BigDecimal {
        require(precision >= 1)
        require(scale >= 0)
        val pattern = if (scale == 0) {
            Regex("^(?:0|-?[1-9][0-9]*)$")
        } else {
            Regex("^-?(?:0|[1-9][0-9]*)\\.[0-9]{$scale}$")
        }
        require(pattern.matches(value)) { "noncanonical fixed-scale decimal" }
        val parsed = try {
            BigDecimal(value)
        } catch (error: NumberFormatException) {
            throw ContractViolation("invalid decimal", error)
        }
        require(!(parsed.signum() == 0 && value.startsWith('-'))) { "negative zero" }
        val significantDigits = value.removePrefix("-").replace(".", "").trimStart('0').length.coerceAtLeast(1)
        require(significantDigits <= precision) { "precision exceeded" }
        require(parsed.scale() == scale) { "scale mismatch" }
        return parsed
    }

    private fun deterministicContentId(domain: String, record: JObject, idField: String): String {
        require(DOMAIN_REGEX.matches(domain)) { "invalid domain" }
        require(record.fields.containsKey(idField)) { "missing explicit ID field" }
        val preimage = LinkedHashMap(record.fields)
        preimage.remove(idField)
        val canonical = canonicalBytes(JObject(preimage))
        val digestInput = domain.toByteArray(StandardCharsets.US_ASCII) + byteArrayOf(0) + canonical
        return "$domain:sha256:${sha256(digestInput)}"
    }

    private fun parseCanonicalJson(raw: ByteArray): JValue {
        val parsed = parseJson(raw)
        require(canonicalBytes(parsed).contentEquals(raw)) { "noncanonical JSON bytes" }
        return parsed
    }

    private fun parseJson(raw: ByteArray): JValue {
        require(raw.isNotEmpty())
        require(!(raw.size >= 3 && raw[0] == 0xEF.toByte() && raw[1] == 0xBB.toByte() && raw[2] == 0xBF.toByte())) {
            "UTF-8 BOM is forbidden"
        }
        val text = try {
            StandardCharsets.UTF_8.newDecoder()
                .onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT)
                .decode(ByteBuffer.wrap(raw))
                .toString()
        } catch (error: Exception) {
            throw ContractViolation("invalid UTF-8", error)
        }
        try {
            STRICT_FACTORY.createParser(text).use { parser ->
                val first = parser.nextToken() ?: throw ContractViolation("empty JSON")
                val value = readValue(parser, first)
                require(parser.nextToken() == null) { "trailing JSON" }
                return value
            }
        } catch (error: ContractViolation) {
            throw error
        } catch (error: Exception) {
            throw ContractViolation("invalid JSON", error)
        }
    }

    private fun readValue(parser: JsonParser, token: JsonToken): JValue = when (token) {
        JsonToken.START_OBJECT -> {
            val fields = linkedMapOf<String, JValue>()
            while (parser.nextToken() != JsonToken.END_OBJECT) {
                require(parser.currentToken == JsonToken.FIELD_NAME)
                val name = parser.currentName()
                require(name.all { it.code in 0x20..0x7E }) { "object keys must be printable ASCII" }
                val valueToken = parser.nextToken() ?: throw ContractViolation("missing object value")
                fields[name] = readValue(parser, valueToken)
            }
            JObject(fields)
        }
        JsonToken.START_ARRAY -> {
            val values = mutableListOf<JValue>()
            while (parser.nextToken() != JsonToken.END_ARRAY) {
                values += readValue(parser, parser.currentToken)
            }
            JArray(values)
        }
        JsonToken.VALUE_STRING -> JString(parser.text)
        JsonToken.VALUE_NUMBER_INT -> {
            val value = parser.longValue
            require(value in -MAX_SAFE_INTEGER..MAX_SAFE_INTEGER) { "integer outside interoperable safe range" }
            JInt(value)
        }
        JsonToken.VALUE_TRUE -> JBool(true)
        JsonToken.VALUE_FALSE -> JBool(false)
        JsonToken.VALUE_NULL -> JNull
        JsonToken.VALUE_NUMBER_FLOAT -> throw ContractViolation("JSON floating-point numbers are forbidden")
        else -> throw ContractViolation("unsupported JSON token $token")
    }

    private fun canonicalBytes(value: JValue): ByteArray {
        val text = buildString { appendCanonical(value) }
        return try {
            val encoded = StandardCharsets.UTF_8.newEncoder()
                .onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT)
                .encode(java.nio.CharBuffer.wrap(text))
            ByteArray(encoded.remaining()).also { encoded.get(it) }
        } catch (error: Exception) {
            throw ContractViolation("canonical UTF-8 encoding failed", error)
        }
    }

    private fun StringBuilder.appendCanonical(value: JValue) {
        when (value) {
            is JObject -> {
                append('{')
                value.fields.keys.sorted().forEachIndexed { index, key ->
                    require(key.all { it.code in 0x20..0x7E })
                    if (index > 0) append(',')
                    appendJsonString(key)
                    append(':')
                    appendCanonical(value.fields.getValue(key))
                }
                append('}')
            }
            is JArray -> {
                append('[')
                value.values.forEachIndexed { index, item ->
                    if (index > 0) append(',')
                    appendCanonical(item)
                }
                append(']')
            }
            is JString -> appendJsonString(value.value)
            is JInt -> {
                require(value.value in -MAX_SAFE_INTEGER..MAX_SAFE_INTEGER)
                append(value.value)
            }
            is JBool -> append(if (value.value) "true" else "false")
            JNull -> append("null")
        }
    }

    private fun StringBuilder.appendJsonString(value: String) {
        append('"')
        value.forEach { character ->
            when (character) {
                '"' -> append("\\\"")
                '\\' -> append("\\\\")
                '\b' -> append("\\b")
                '\u000C' -> append("\\f")
                '\n' -> append("\\n")
                '\r' -> append("\\r")
                '\t' -> append("\\t")
                else -> if (character.code < 0x20) append("\\u%04x".format(character.code)) else append(character)
            }
        }
        append('"')
    }

    private fun fixtureBytes(): ByteArray =
        javaClass.getResourceAsStream(FIXTURE_RESOURCE)?.use { it.readBytes() }
            ?: throw AssertionError("missing test resource $FIXTURE_RESOURCE")

    private fun sha256(raw: ByteArray): String =
        MessageDigest.getInstance("SHA-256")
            .digest(raw)
            .joinToString("") { "%02x".format(it.toInt() and 0xFF) }

    private fun requireExactKeys(value: JObject, expected: Set<String>, label: String) {
        require(value.fields.keys == expected) {
            "$label keys differ: expected=$expected actual=${value.fields.keys}"
        }
    }

    private fun expectViolation(action: () -> Unit) {
        try {
            action()
            fail("expected contract rejection")
        } catch (_: ContractViolation) {
            // Expected.
        } catch (_: IllegalArgumentException) {
            // Kotlin require() is used only by this test-local validator.
        }
    }

    private fun String.bytes(): ByteArray = toByteArray(StandardCharsets.UTF_8)

    private sealed interface JValue
    private data class JObject(val fields: LinkedHashMap<String, JValue>) : JValue {
        fun required(name: String): JValue = fields[name] ?: throw ContractViolation("missing $name")
        fun string(name: String): String = (required(name) as? JString)?.value ?: throw ContractViolation("$name must be string")
        fun integer(name: String): Long = (required(name) as? JInt)?.value ?: throw ContractViolation("$name must be integer")
        fun boolean(name: String): Boolean = (required(name) as? JBool)?.value ?: throw ContractViolation("$name must be Boolean")
        fun array(name: String): JArray = required(name) as? JArray ?: throw ContractViolation("$name must be array")
    }
    private data class JArray(val values: List<JValue>) : JValue {
        fun strings(label: String): List<String> = values.mapIndexed { index, value ->
            (value as? JString)?.value ?: throw ContractViolation("$label[$index] must be string")
        }
        fun objects(label: String): List<JObject> = values.mapIndexed { index, value ->
            value as? JObject ?: throw ContractViolation("$label[$index] must be object")
        }
    }
    private data class JString(val value: String) : JValue
    private data class JInt(val value: Long) : JValue
    private data class JBool(val value: Boolean) : JValue
    private data object JNull : JValue

    private fun JValue.asObject(label: String): JObject = this as? JObject ?: throw ContractViolation("$label must be object")
    private fun JValue.asArray(label: String): JArray = this as? JArray ?: throw ContractViolation("$label must be array")
    private fun JValue.asString(label: String): String = (this as? JString)?.value ?: throw ContractViolation("$label must be string")
    private fun JValue.asInteger(label: String): Long = (this as? JInt)?.value ?: throw ContractViolation("$label must be integer")
    private fun JValue.asBoolean(label: String): Boolean = (this as? JBool)?.value ?: throw ContractViolation("$label must be Boolean")

    private fun obj(vararg entries: Pair<String, JValue>): JObject = JObject(linkedMapOf(*entries))
    private fun arr(vararg entries: JValue): JArray = JArray(entries.toList())

    private class ContractViolation(message: String, cause: Throwable? = null) : IllegalArgumentException(message, cause)

    private companion object {
        const val FIXTURE_RESOURCE = "/fixtures/proposed/scoring_contract_v2.json"
        const val FIXTURE_SHA256 = "e6b7b5c79c3dbcc6f42f2e3bbb054c48229907a73264f59f92c8e66ffc459d99"
        const val MAX_SAFE_INTEGER = 9_007_199_254_740_991L
        const val EXPECTED_SCORE_ID = "pantryproof.candidate-score-evidence.v2:sha256:ce145551aa8e17ad765f2516504bcadb996c76b01b03072665116eab9761da21"
        const val EXPECTED_ADMISSION_ID = "pantryproof.pre-score-admission.v2:sha256:73724e95b7e187462af91f55bb891045503564c08e906c664062880f3b6cd58e"

        val DOMAIN_REGEX = Regex("^[a-z][a-z0-9.-]*\\.v[0-9]+$")
        val STRICT_FACTORY: JsonFactory =
            JsonFactory.builder()
                .enable(StreamReadFeature.STRICT_DUPLICATE_DETECTION)
                .build()

        val TOP_LEVEL_KEYS = linkedSetOf(
            "claims_empirical_validity", "claims_operational_trust", "decimal_cases",
            "feature_slot_order", "fixture_version", "invalid_state_examples", "notes",
            "record_version", "schema_id", "schema_version", "synthetic_only", "valid_state_examples",
        )
        val DECIMAL_CASE_KEYS = linkedSetOf("accepted", "precision", "scale", "value")
        val SCORE_EXAMPLE_KEYS = linkedSetOf("admission_state", "name", "raw_score", "score_status")
        val ZERO_BYPASS_KEYS = linkedSetOf(
            "admitted_candidate_count", "completion_state", "name", "resolver_invocation",
            "resolver_result", "trusted_scorer_binding",
        )
        val ENVELOPE_KEYS = linkedSetOf("record", "record_type", "schema_id", "schema_version")
        val ADMISSION_STATES = setOf(
            "ADMITTED",
            "NOT_APPLICABLE_CONSTRAINT_REJECTED",
            "NOT_APPLICABLE_CONSTRAINT_UNAVAILABLE",
            "REJECTED_PRICE_ONLY_SUPPORT",
        )
        val SCORE_STATES = setOf("AVAILABLE", "NOT_APPLICABLE")
    }
}
