package com.pantryproof.prototype.ui

import com.pantryproof.prototype.data.InventoryCategory
import com.pantryproof.prototype.data.InventoryUnit
import com.pantryproof.prototype.data.Receipt
import com.pantryproof.prototype.data.ReceiptItem
import com.pantryproof.prototype.data.PresentedReceipt
import java.math.BigDecimal
import java.time.LocalDate
import java.time.format.DateTimeParseException

data class EditableReceiptItem(
    val id: String,
    var description: String,
    var quantity: String,
    var unitPrice: String,
    var lineTotal: String,
    var category: InventoryCategory = InventoryCategory.UNCATEGORIZED,
    var unit: InventoryUnit = InventoryUnit.UNKNOWN,
)

data class EditableReceipt(
    var storeName: String,
    var purchaseDate: String,
    val items: MutableList<EditableReceiptItem>,
    var receiptTotal: String,
    val manualConfirmationId: String? = null,
) {
    fun deepCopy() = copy(items = items.map(EditableReceiptItem::copy).toMutableList())

    fun updateField(key: String, value: String): Boolean {
        when (key) {
            "storeName" -> {
                if (storeName == value) return false
                storeName = value
            }
            "purchaseDate" -> {
                if (purchaseDate == value) return false
                purchaseDate = value
            }
            "receiptTotal" -> {
                if (receiptTotal == value) return false
                receiptTotal = value
            }
            else -> {
                val segments = key.split('.')
                val index = segments.getOrNull(1)?.toIntOrNull() ?: return false
                val item = items.getOrNull(index) ?: return false
                when (segments.getOrNull(2)) {
                    "description" -> {
                        if (item.description == value) return false
                        item.description = value
                    }
                    "quantity" -> {
                        if (item.quantity == value) return false
                        item.quantity = value
                    }
                    "unitPrice" -> {
                        if (item.unitPrice == value) return false
                        item.unitPrice = value
                    }
                    "lineTotal" -> {
                        if (item.lineTotal == value) return false
                        item.lineTotal = value
                    }
                    else -> return false
                }
            }
        }
        return true
    }

    companion object {
        fun from(receipt: Receipt) = EditableReceipt(
            storeName = receipt.storeName,
            purchaseDate = receipt.purchaseDate.toString(),
            items = receipt.items.map { item ->
                EditableReceiptItem(
                    id = item.id,
                    description = item.description,
                    quantity = item.quantity.toString(),
                    unitPrice = item.unitPrice?.toPlainString().orEmpty(),
                    lineTotal = item.lineTotal.toPlainString(),
                )
            }.toMutableList(),
            receiptTotal = receipt.receiptTotal.toPlainString(),
        )

        fun from(receipt: PresentedReceipt) = EditableReceipt(
            storeName = receipt.storeName.value.orEmpty(),
            purchaseDate = receipt.purchaseDate.value.orEmpty(),
            items = receipt.items.map { item ->
                EditableReceiptItem(
                    id = item.rowId,
                    description = item.description.value.orEmpty(),
                    quantity = item.quantity.value.orEmpty(),
                    unitPrice = item.unitPrice.value.orEmpty(),
                    lineTotal = item.lineTotal.value.orEmpty(),
                )
            }.toMutableList(),
            receiptTotal = receipt.receiptTotal.value.orEmpty(),
        )
    }
}

internal data class ManualPurchaseItem(
    val id: String,
    val description: String,
    val quantity: BigDecimal,
    val unit: InventoryUnit,
    val unitPrice: BigDecimal?,
    val lineTotal: BigDecimal,
    val category: InventoryCategory,
) {
    val calculatedLineTotal: BigDecimal?
        get() = unitPrice?.let { MoneyFormatter.roundToCents(it.multiply(quantity)) }
}

internal data class ManualPurchase(
    val storeName: String,
    val purchaseDate: LocalDate,
    val items: List<ManualPurchaseItem>,
    val receiptTotal: BigDecimal,
)

data class ReceiptValidationResult<out T>(
    val receipt: T?,
    val errors: Map<String, String>,
) {
    val isValid: Boolean get() = receipt != null && errors.isEmpty()
    val firstInvalidFieldKey: String? get() = errors.keys.firstOrNull()
}

data class ManualArithmeticWarnings(
    val mismatchedLineNumbers: List<Int>,
    val receiptTotalMismatch: Boolean,
)

object ReceiptValidator {
    const val MAX_MANUAL_ITEMS = 30
    internal const val MAX_MANUAL_QUANTITY_INPUT_LENGTH = 160
    internal const val FUTURE_PURCHASE_DATE_ERROR = "Purchase date cannot be in the future."

    internal enum class PurchaseDateProblem { INVALID, FUTURE }

    private val manualAmount = Regex("[0-9]+(?:\\.[0-9]{1,2})?")
    private val manualDate = Regex("[0-9]{4}-[0-9]{2}-[0-9]{2}")

    internal fun parsePurchaseDate(value: String): LocalDate? {
        val trimmed = value.trim()
        if (!manualDate.matches(trimmed)) return null
        return try {
            LocalDate.parse(trimmed)
        } catch (_: DateTimeParseException) {
            null
        }
    }

    internal fun purchaseDateProblem(date: LocalDate?, today: LocalDate = LocalDate.now()): PurchaseDateProblem? =
        when {
            date == null -> PurchaseDateProblem.INVALID
            date.isAfter(today) -> PurchaseDateProblem.FUTURE
            else -> null
        }

    internal fun manualArithmeticWarnings(validatedReceipt: ManualPurchase): ManualArithmeticWarnings {
        var lineSum = BigDecimal.ZERO
        val mismatchedLines = buildList {
            validatedReceipt.items.forEachIndexed { index, item ->
                lineSum = lineSum.add(item.lineTotal)
                val calculated = item.calculatedLineTotal
                if (calculated != null && calculated.compareTo(item.lineTotal) != 0) {
                    add(index + 1)
                }
            }
        }
        return ManualArithmeticWarnings(
            mismatchedLines,
            lineSum.compareTo(validatedReceipt.receiptTotal) != 0,
        )
    }

    internal fun validateManual(
        draft: EditableReceipt,
        today: LocalDate = LocalDate.now(),
    ): ReceiptValidationResult<ManualPurchase> {
        if (draft.items.size > MAX_MANUAL_ITEMS) {
            return ReceiptValidationResult(
                null,
                mapOf("items" to "This receipt can have up to $MAX_MANUAL_ITEMS items."),
            )
        }
        val validated = validateFields(draft) { item, key, fieldErrors ->
            val parsed = parseManualQuantity(item.quantity, item.unit)
            if (parsed == null) fieldErrors[key] = manualQuantityError(item.unit)
            parsed
        }
        val errors = validated.errors.toMutableMap()
        when (purchaseDateProblem(parsePurchaseDate(draft.purchaseDate), today)) {
            PurchaseDateProblem.INVALID -> errors.putIfAbsent("purchaseDate", "Use a valid date in YYYY-MM-DD format.")
            PurchaseDateProblem.FUTURE -> errors["purchaseDate"] = FUTURE_PURCHASE_DATE_ERROR
            null -> Unit
        }
        if (draft.items.isEmpty()) errors["items"] = "Add at least one item."

        fun checkAmount(key: String, raw: String) {
            if (!manualAmount.matches(raw.trim())) {
                errors.putIfAbsent(key, "Enter a plain amount in RM, for example 6.50.")
            }
        }
        draft.items.forEachIndexed { index, item ->
            val prefix = "item.$index"
            if (item.unitPrice.isNotBlank()) checkAmount("$prefix.unitPrice", item.unitPrice)
            checkAmount("$prefix.lineTotal", item.lineTotal)
        }
        checkAmount("receiptTotal", draft.receiptTotal)
        val receipt = validated.receipt?.takeIf { errors.isEmpty() }?.let { purchase ->
            purchase.copy(
                receiptTotal = purchase.receiptTotal.setScale(2),
                items = purchase.items.map { item ->
                    item.copy(unitPrice = item.unitPrice?.setScale(2), lineTotal = item.lineTotal.setScale(2))
                },
            )
        }
        return ReceiptValidationResult(receipt, errors)
    }

    internal fun parseManualQuantity(raw: String, unit: InventoryUnit): BigDecimal? =
        if (raw.length > MAX_MANUAL_QUANTITY_INPUT_LENGTH) null
        else unit.parse(raw)?.takeIf { it.signum() > 0 && unit.stores(it) }

    internal fun manualQuantityError(unit: InventoryUnit): String = when {
        unit == InventoryUnit.UNKNOWN -> "Enter a whole quantity from 1 to 99 or select a compatible purchase unit."
        unit.fractionalPlaces == 0 -> "Enter a whole quantity from 1 to ${unit.maximum.toPlainString()}."
        else -> "Enter a quantity above zero and at most ${unit.maximum.toPlainString()}, with up to ${unit.fractionalPlaces} decimal places."
    }

    fun validate(draft: EditableReceipt): ReceiptValidationResult<Receipt> {
        val validated = validateFields(draft) { item, key, errors ->
            val quantity = item.quantity.trim().toIntOrNull()
            when {
                quantity == null || quantity <= 0 -> {
                    errors[key] = "Quantity must be a whole number above zero."
                    null
                }
                quantity > PantryUiState.MAX_INVENTORY_QUANTITY -> {
                    errors[key] = "Quantity must be ${PantryUiState.MAX_INVENTORY_QUANTITY} or less."
                    null
                }
                else -> quantity.toBigDecimal()
            }
        }
        return ReceiptValidationResult(validated.receipt?.let { receipt ->
            Receipt(receipt.storeName, receipt.purchaseDate, receipt.items.map {
                ReceiptItem(it.id, it.description, it.quantity.intValueExact(), it.unitPrice, it.lineTotal)
            }, receipt.receiptTotal)
        }, validated.errors)
    }

    private fun validateFields(
        draft: EditableReceipt,
        parseQuantity: (EditableReceiptItem, String, MutableMap<String, String>) -> BigDecimal?,
    ): ReceiptValidationResult<ManualPurchase> {
        val errors = linkedMapOf<String, String>()
        val store = draft.storeName.trim()
        if (store.isEmpty()) errors["storeName"] = "Store name is required."

        val date = try {
            LocalDate.parse(draft.purchaseDate.trim())
        } catch (_: DateTimeParseException) {
            errors["purchaseDate"] = "Use a valid date in YYYY-MM-DD format."
            null
        }

        val items = draft.items.mapIndexed { index, item ->
            val prefix = "item.$index"
            val description = item.description.trim()
            if (description.isEmpty()) {
                errors["$prefix.description"] = "Item description is required."
            }

            val quantity = parseQuantity(item, "$prefix.quantity", errors)

            val unitPrice = if (item.unitPrice.isBlank()) {
                null
            } else {
                parseMoney(item.unitPrice, "$prefix.unitPrice", errors)
            }
            val lineTotal = parseMoney(item.lineTotal, "$prefix.lineTotal", errors)

            if (description.isNotEmpty() && quantity != null && lineTotal != null) {
                ManualPurchaseItem(item.id, description, quantity, item.unit, unitPrice, lineTotal, item.category)
            } else {
                null
            }
        }

        val receiptTotal = parseMoney(draft.receiptTotal, "receiptTotal", errors)
        val receipt = if (errors.isEmpty() && date != null && receiptTotal != null) {
            ManualPurchase(store, date, items.filterNotNull(), receiptTotal)
        } else {
            null
        }
        return ReceiptValidationResult(receipt, errors)
    }

    private fun parseMoney(
        raw: String,
        key: String,
        errors: MutableMap<String, String>,
    ): BigDecimal? {
        val value = raw.trim().toBigDecimalOrNull()
        if (value == null || value < BigDecimal.ZERO) {
            errors[key] = "Enter a non-negative amount, for example 6.50."
            return null
        }
        if (value.scale() > 2) {
            errors[key] = "Use no more than two decimal places."
            return null
        }
        return value
    }
}
