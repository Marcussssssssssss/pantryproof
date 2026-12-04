package com.pantryproof.prototype.data

import java.time.LocalDate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class InventoryBatchTest {
    @Test fun consumptionUsesFefoBeforeUndatedFifoAndDoesNotPartiallyOverdraw() {
        val late = batch("late", "1", LocalDate.of(2026, 12, 12))
        val firstUndated = batch("first-undated", "1")
        val early = batch("early", "1", LocalDate.of(2026, 12, 6))
        val secondUndated = batch("second-undated", "1")
        val batches = listOf(late, firstUndated, early, secondUndated)
        assertEquals(listOf("1", "1", "0", "1"), quantities(adjustProductBatches(batches, emptyMap(), -1)))
        assertEquals(listOf("0", "0", "0", "1"), quantities(adjustProductBatches(batches, emptyMap(), -3)))
        assertNull(adjustProductBatches(batches, emptyMap(), -5))
    }

    @Test fun undatedBatchesUseConfirmedPurchaseDatesWhenAvailable() {
        val recent = batch("recent", "2")
        val old = batch("old", "1")
        val provenance = mapOf(
            recent.id to provenance(LocalDate.of(2026, 12, 4)),
            old.id to provenance(LocalDate.of(2026, 12, 2)),
        )
        val batches = listOf(recent, old)
        assertEquals(listOf("2", "0"), quantities(adjustProductBatches(batches, provenance, -1)))
        assertEquals(listOf("3", "1"), quantities(adjustProductBatches(batches, provenance, 1)))
    }

    @Test fun correctionsKeepQuantityScaleAndLimitsForEveryBatch() {
        val measured = batch("measured", "1.000", unit = InventoryUnit.KILOGRAM)
        val full = batch("full", "999999.999", unit = InventoryUnit.KILOGRAM)
        assertEquals(listOf("1.001", "999999.999"), quantities(adjustProductBatches(listOf(measured, full), emptyMap(), 1)))
        assertNull(adjustProductBatches(listOf(full), emptyMap(), 1))
        assertNull(adjustProductBatches(listOf(measured, batch("incompatible", "1")), emptyMap(), 1))
    }

    private fun batch(id: String, quantity: String, expiry: LocalDate? = null, unit: InventoryUnit = InventoryUnit.EACH) =
        InventoryItem(id, "QUAKER OAT SEGERA 1KG", quantity.toBigDecimal(), ManualInventoryStore.ROW_STATE,
            unit, InventoryMetadata(expiryDate = expiry))

    private fun provenance(date: LocalDate) = InventoryBatchProvenance(date, "1".toBigDecimal(), "Test market", "test")
    private fun quantities(batches: List<InventoryItem>?) = batches?.map { it.quantity.toPlainString() }
}
