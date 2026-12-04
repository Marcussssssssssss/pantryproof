package com.pantryproof.prototype.ui

import com.pantryproof.prototype.data.InventoryCategory
import com.pantryproof.prototype.data.InventoryItem
import com.pantryproof.prototype.data.InventoryMetadata
import com.pantryproof.prototype.data.InventoryProduct
import com.pantryproof.prototype.data.InventoryUnit
import com.pantryproof.prototype.data.InventoryWarning
import com.pantryproof.prototype.data.ManualInventoryStore
import java.time.LocalDate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class InventoryProductTest {
    private val today = LocalDate.of(2026, 12, 4)
    private val oats = "QUAKER OAT SEGERA 1KG"

    @Test
    fun receiptBatchesWithMatchingPackagedDescriptionProjectAsOneProduct() {
        val first = purchase(1, expiry = today.plusDays(2))
        val second = purchase(2, name = " quaker  oat\tSEGERA 1kg ", expiry = today.plusDays(6))

        val product = InventoryProduct.group(listOf(first, second)).single()

        assertEquals(oats, product.name)
        assertEquals("2 each", product.quantityLabel)
        assertEquals(today.plusDays(2), product.earliestExpiry)
        assertEquals(listOf(InventoryWarning.EXPIRING_SOON), product.warnings(today))
        assertSame(first, product.batches[0])
        assertSame(second, product.batches[1])
        assertEquals(today.plusDays(6), product.batches[1].household.expiryDate)
    }

    @Test
    fun ambiguousProductsAndMetadataConflictsStaySeparate() {
        val first = purchase(1)
        val distinct = listOf(
            purchase(2, name = "QUAKER OAT SEGERA 500G"),
            purchase(3, name = "QUAKER OAT COKLAT 1KG"),
            purchase(4, name = "$oats SKU-A2"),
            purchase(5, name = "$oats SKU-A3"),
            purchase(6, unit = InventoryUnit.KILOGRAM),
            purchase(7, unit = InventoryUnit.UNKNOWN),
            purchase(8, unit = InventoryUnit.UNKNOWN),
            purchase(9, category = InventoryCategory.UNCATEGORIZED),
            purchase(10, minimum = "1"),
            purchase(11, name = "OAT SEGERA"),
            purchase(12, name = "OAT SEGERA"),
            purchase(13, name = "OAT SKU-ABC1KG"),
            purchase(14, name = "OAT SKU-ABC1KG"),
            purchase(15, name = "1KG"),
            purchase(16, name = "1KG"),
            first.copy(id = "${ManualInventoryStore.STANDALONE_ROW_PREFIX}one"),
            first.copy(id = "receipt-preview"),
        )

        val projected = InventoryProduct.group(listOf(first) + distinct)

        assertEquals(distinct.size + 1, projected.size)
        assertTrue(projected.all { it.batches.size == 1 })
    }

    @Test
    fun combinedWarningsUseActiveStockAndCommonMinimumThreshold() {
        val old = purchase(1, quantity = "0", expiry = today.minusDays(1), minimum = "2.0", unit = InventoryUnit.KILOGRAM)
        val fresh = purchase(2, quantity = "1.250", expiry = today.plusDays(5), minimum = "2.00", unit = InventoryUnit.KILOGRAM)

        val product = InventoryProduct.group(listOf(old, fresh)).single()
        assertEquals("1.250 kg", product.quantityLabel)
        assertEquals(today.plusDays(5), product.earliestExpiry)
        assertEquals(listOf(InventoryWarning.LOW_STOCK), product.warnings(today))

        val depleted = InventoryProduct.group(listOf(old, fresh.copy(quantity = 0.toBigDecimal()))).single()
        assertNull(depleted.earliestExpiry)
        assertEquals(listOf(InventoryWarning.OUT_OF_STOCK), depleted.warnings(today))
    }

    @Test
    fun filteredProductKeepsAllBatchesAndSortUsesCombinedQuantity() {
        val first = purchase(1, quantity = "2")
        val competing = purchase(2, name = "LACTEL SNACK YOGURT COKLAT 130G", quantity = "3", category = InventoryCategory.DAIRY_EGGS)
        val second = purchase(3, quantity = "2").copy(id = "${ManualInventoryStore.ROW_PREFIX}different-purchase")
        val raw = listOf(first, competing, second)
        val all = InventoryProduct.group(raw)
        val browse = InventoryBrowseProjection(sort = InventoryBrowseProjection.Sort.QUANTITY_DESCENDING)
        assertEquals(listOf(oats, competing.name), browse.projectProducts(all).map(InventoryProduct::name))
        assertEquals(2, sageCategoryGroups(raw, all, InventoryProduct::category).values.sumOf { it.size })

        browse.source = InventoryBrowseProjection.Source.MANUAL
        browse.query = " oat   segera "
        val product = browse.projectProducts(all).single()
        assertEquals("4 each", product.quantityLabel)
        assertEquals(listOf(first, second), product.batches)
    }

    private fun purchase(
        number: Int,
        name: String = oats,
        quantity: String = "1",
        expiry: LocalDate? = null,
        unit: InventoryUnit = InventoryUnit.EACH,
        category: InventoryCategory = InventoryCategory.DRY_FOOD,
        minimum: String? = null,
    ) = InventoryItem(
        "${ManualInventoryStore.LIVE_ROW_PREFIX}$number", name, quantity.toBigDecimal(),
        ManualInventoryStore.LIVE_ROW_STATE, unit, InventoryMetadata(category, expiry, minimum?.toBigDecimal()),
    )
}
