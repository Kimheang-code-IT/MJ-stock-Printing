<script setup lang="ts">
import { formatMoney } from '~/composables/module/useModule'
import type { PosCartLine } from '~/utils/pos/cart'
import { cartSubtotal, lineAreaM2, lineBaseQuantity, lineBilledQuantity, lineNet, linePieceCount } from '~/utils/pos/cart'

const props = withDefaults(defineProps<{
  cart: PosCartLine[]
  disabled?: boolean
  /** ONE sale currency for the whole cart (USD | KHR) — header selector. */
  saleCurrency?: 'USD' | 'KHR'
  /** Return mode: the original price is preserved (read-only);
   *  only the return quantity is editable. */
  returnMode?: boolean
}>(), {
  disabled: false,
  saleCurrency: 'USD',
  returnMode: false,
})

const emit = defineEmits<{
  setQty: [lineKey: string, value: number]
  addService: []
  updateDescription: [lineKey: string, value: string]
  updateNote: [lineKey: string, value: string]
  updateDimensions: [lineKey: string, height: number | undefined, width: number | undefined]
  updatePrice: [lineKey: string, unitPrice: number]
  updateSaleCurrency: [value: 'USD' | 'KHR']
  selectUom: [lineKey: string, uomId: string]
  remove: [lineKey: string]
  clear: []
  back: []
  next: []
}>()

const { t } = useI18n()

const currencyOptions = [
  { value: 'USD' as const, symbol: '$', labelKey: 'app.pos.currencyUsd' },
  { value: 'KHR' as const, symbol: '៛', labelKey: 'app.pos.currencyKhr' },
]

/** Cart amounts are stored in the sale currency — no conversion here. */
const money = (value: unknown) => formatMoney(Number(value || 0), props.saleCurrency)
const subtotal = computed(() => cartSubtotal(props.cart))

/** Area in m² shown for a line, or null for a plain count line. */
function lineArea(line: PosCartLine): number | null {
  return line.areaM2 ?? lineAreaM2(line)
}

/** Stock ceiling for the line's qty input, minus what the sibling lines of
 *  the SAME product already hold (the same product can sit on several lines). */
function lineMax(line: PosCartLine): number {
  const used = props.cart
    .filter(item => item !== line && item.productId === line.productId)
    .reduce((sum, item) => sum + lineBaseQuantity(item), 0)
  const stockLeft = Math.max(0, Number(line.availableStock || 0) - used)
  const area = lineArea(line)
  if (area != null && area > 0 && line.pieces != null) {
    return Math.max(0, Math.floor((stockLeft + 1e-9) / area))
  }
  const factor = Number(line.uomFactor || 1)
  if (!(factor > 0)) return stockLeft
  return Math.max(0, Math.floor((stockLeft + 1e-9) / factor))
}

function onDimensionInput(line: PosCartLine, field: 'height' | 'width', value: unknown) {
  const parsed = value == null || value === '' ? undefined : Number(value)
  const amount = parsed != null && Number.isFinite(parsed) && parsed > 0 ? parsed : undefined
  const height = field === 'height' ? amount : line.height
  const width = field === 'width' ? amount : line.width
  emit('updateDimensions', line.key, height, width)
}

function onPriceInput(line: PosCartLine, value: unknown) {
  const amount = Number(value ?? 0)
  emit('updatePrice', line.key, Number.isFinite(amount) ? Math.max(0, amount) : 0)
}

/** Typed quantity input: clamped to [1, lineMax] so typing can never exceed
 *  the available stock. */
function onQtyInput(line: PosCartLine, value: unknown) {
  const parsed = Number(value)
  const max = lineMax(line)
  if (Number.isFinite(parsed)) emit('setQty', line.key, Math.max(1, Math.min(max, Math.round(parsed))))
  else emit('setQty', line.key, line.quantity)
}

/** TEMPORARY per-invoice extra text: stored on the cart line only; the
 *  backend appends it to the sale item's product-name snapshot. */
function onNoteInput(line: PosCartLine, value: unknown) {
  emit('updateNote', line.key, String(value ?? ''))
}
</script>

<template>
  <section class="flex min-h-0 min-w-0 w-full flex-1 flex-col overflow-hidden bg-default lg:w-auto lg:flex-[13] lg:border-l lg:border-default">
    <div class="flex items-center justify-between border-b border-default px-3 py-2.5">
      <div class="flex items-center gap-2">
        <h2 class="text-sm font-semibold">
          {{ t('app.pos.cart') }}
          <span
            v-if="cart.length"
            class="ml-1 text-muted"
          >({{ cart.length }})</span>
        </h2>
        <!-- Global sale-currency selector: drives every cart amount. -->
        <UFieldGroup>
          <UButton
            v-for="option in currencyOptions"
            :key="option.value"
            size="xs"
            :label="option.symbol"
            :color="saleCurrency === option.value ? 'primary' : 'neutral'"
            :variant="saleCurrency === option.value ? 'soft' : 'outline'"
            :disabled="disabled || returnMode"
            :title="t(option.labelKey)"
            :aria-label="t(option.labelKey)"
            :aria-pressed="saleCurrency === option.value"
            @click="emit('updateSaleCurrency', option.value)"
          />
        </UFieldGroup>
      </div>
      <div class="flex items-center gap-1">
        <!-- Manual service line: description + amount, no product/stock. -->
        <UButton
          size="xs"
          color="primary"
          variant="soft"
          icon="i-lucide-plus"
          :label="t('app.pos.addService')"
          :disabled="disabled || returnMode"
          @click="emit('addService')"
        />
        <UButton
          size="xs"
          color="neutral"
          variant="ghost"
          :disabled="!cart.length || disabled"
          :label="t('app.pos.clearCart')"
          @click="emit('clear')"
        />
      </div>
    </div>

    <div class="min-h-0 flex-1 overflow-y-auto">
      <!-- Column headers: image · product · unit price · qty · amount · remove. -->
      <div class="flex items-center gap-x-2 border-b border-default bg-elevated/40 px-2 text-[10px] font-semibold uppercase tracking-wide text-muted">
        <span class="size-9 shrink-0" />
        <span class="min-w-0 flex-1">{{ t('app.pos.product') }}</span>
        <span class="w-40 shrink-0 text-center">{{ t('app.pos.height') }} / {{ t('app.pos.width') }}</span>
        <span v-if="!returnMode" class="w-16 shrink-0 text-center">{{ t('app.pos.areaM2') }}</span>
        <span class="w-32 shrink-0 text-right">{{ t('app.pos.unitPrice') }}</span>
        <span class="w-24 shrink-0 text-center">{{ t('app.pos.qty') }}</span>
        <span class="w-28 shrink-0 text-right">{{ t('app.pos.amount') }}</span>
        <span class="w-7 shrink-0" />
      </div>

      <!-- One row per line: image · name · unit price · qty · total · remove. -->
      <div
        v-for="line in cart"
        :key="line.key"
        class="flex flex-wrap items-center gap-x-2 gap-y-1.5 border-b border-default px-2 py-2"
      >
        <div class="relative size-9 shrink-0 overflow-visible">
          <div class="size-9 overflow-hidden rounded-sm bg-elevated">
            <img
              v-if="line.imageUrl"
              :src="line.imageUrl"
              :alt="line.name"
              class="h-full w-full object-cover"
            >
            <div
              v-else
              class="flex h-full w-full items-center justify-center text-muted"
            >
              <UIcon
                :name="line.isService ? 'i-lucide-wrench' : 'i-lucide-package'"
                class="size-4 opacity-40"
              />
            </div>
          </div>
        </div>

        <!-- Manual SERVICE line: the description is typed straight in the row. -->
        <UInput
          v-if="line.isService"
          :model-value="line.name"
          size="sm"
          class="min-w-48 flex-1"
          :placeholder="t('app.pos.serviceDescription')"
          :aria-label="t('app.pos.serviceDescription')"
          :disabled="disabled || returnMode"
          @update:model-value="value => emit('updateDescription', line.key, String(value))"
        />
        <div v-else class="min-w-0 flex-1">
          <p class="flex min-w-0 items-center text-sm font-medium">
            <span class="truncate">{{ line.name }}</span>
            <!-- Dynamic UOM select: sell in ANY of the product's units (base +
                 conversions) straight from the cart line. -->
            <USelect
              v-if="!returnMode && !disabled && lineArea(line) == null && (line.availableUoms?.length || 0) > 1"
              :model-value="line.uomId || line.availableUoms?.[0]?.uomId"
              :items="(line.availableUoms || []).map(uom => ({
                label: uom.symbol ? `${uom.code} (${uom.symbol})` : uom.code,
                value: uom.uomId,
              }))"
              size="xs"
              class="ms-1 w-32 shrink-0"
              :aria-label="t('app.pos.changeUom')"
              @update:model-value="value => emit('selectUom', line.key, String(value))"
            />
            <span
              v-else-if="line.uomCode"
              class="ms-1 shrink-0 rounded-sm bg-elevated px-1 py-0.5 text-[10px] font-medium text-muted"
            >{{ line.uomSymbol || line.uomCode }}</span>
          </p>
          <!-- TEMPORARY invoice-only extra text: saved on THIS sale item only
               (appended to the printed name); the real product name never changes. -->
          <UInput
            v-if="!returnMode"
            :model-value="line.note || ''"
            size="xs"
            class="mt-1 max-w-72"
            :placeholder="t('app.pos.invoiceExtraText')"
            :aria-label="t('app.pos.invoiceExtraText')"
            :disabled="disabled"
            @update:model-value="onNoteInput(line, $event)"
          />
        </div>

        <!-- Sold-by-area: Height × Width (metres) → billed m². Services have none. -->
        <div v-if="!line.isService" class="flex w-40 shrink-0 items-center justify-center gap-1">
          <UInput
            :model-value="line.height"
            type="number"
            min="0"
            step="any"
            inputmode="decimal"
            size="sm"
            class="app-no-spinner w-16"
            :placeholder="t('app.pos.heightShort')"
            :disabled="disabled || returnMode"
            @update:model-value="onDimensionInput(line, 'height', $event)"
          />
          <UInput
            :model-value="line.width"
            type="number"
            min="0"
            step="any"
            inputmode="decimal"
            size="sm"
            class="app-no-spinner w-20"
            :placeholder="t('app.pos.widthShort')"
            :disabled="disabled || returnMode"
            @update:model-value="onDimensionInput(line, 'width', $event)"
          />
        </div>
        <span v-if="!returnMode && !line.isService" class="w-16 shrink-0 text-center text-sm tabular-nums">
          <!-- Billed m² = height × width × qty (pieces); display only. -->
          {{ lineArea(line) == null ? '—' : lineBilledQuantity(line) }}
        </span>

        <!-- Unit price: inline direct edit. -->
        <CommonAppMoneyField
          inline
          :model-value="line.unitPrice"
          :currency="saleCurrency"
          :min="0"
          :step="0.01"
          size="md"
          align="right"
          class="w-32 shrink-0"
          :disabled="disabled || returnMode"
          @update:model-value="onPriceInput(line, $event)"
        />

        <!-- Quantity: NEW area lines step PIECES (billed m² = m² × pieces);
             return/edit area lines show the billed m² read-only; services are
             1 unit; other lines use a typeable quantity field. -->
        <div class="flex w-24 shrink-0 items-center justify-center">
          <template v-if="line.isService && !returnMode">
            <span class="text-sm font-medium tabular-nums">1</span>
          </template>
          <template v-else-if="lineArea(line) != null && line.pieces == null">
            <!-- Stored area line: QTY shows pieces (billed m² ÷ per-piece
                 area); the billed m² total stays in the m² column. -->
            <span class="text-sm font-medium tabular-nums">{{ linePieceCount(line) }}</span>
          </template>
          <template v-else>
            <!-- Typeable quantity field (same [1, stock] clamp as before;
                 native spinner arrows hidden). -->
            <UInput
              :model-value="line.quantity"
              type="number"
              :min="1"
              :max="lineMax(line)"
              step="1"
              inputmode="numeric"
              size="sm"
              class="w-20"
              :ui="{ base: '[appearance:textfield] [&::-webkit-outer-spin-button]:appearance-none [&::-webkit-inner-spin-button]:appearance-none' }"
              :disabled="disabled"
              :aria-label="t('app.pos.qty')"
              @update:model-value="onQtyInput(line, $event)"
            />
          </template>
        </div>

        <span class="w-28 shrink-0 text-right text-sm font-semibold tabular-nums">
          {{ money(lineNet(line)) }}
        </span>

        <!-- Remove line (end of row, red). -->
        <UButton
          size="sm"
          color="error"
          variant="ghost"
          icon="i-lucide-trash-2"
          square
          class="w-7 shrink-0"
          :disabled="disabled"
          :aria-label="t('app.pos.removeItem')"
          @click="emit('remove', line.key)"
        />
      </div>

      <p
        v-if="!cart.length"
        class="p-4 text-sm text-muted"
      >
        {{ t('app.pos.emptyCart') }}
      </p>
    </div>

    <!-- Subtotal + Back / Next. -->
    <div class="border-t border-default px-3 py-2.5">
      <div class="flex items-center justify-between">
        <span class="text-sm font-semibold uppercase">{{ t('app.pos.subtotal') }}</span>
        <span class="text-lg font-bold tabular-nums">{{ money(subtotal) }}</span>
      </div>
      <div class="mt-2 flex gap-2">
        <UButton
          class="h-12 flex-1 justify-center"
          color="neutral"
          variant="soft"
          icon="i-lucide-arrow-left"
          :label="t('common.back')"
          @click="emit('back')"
        />
        <UButton
          class="h-12 flex-1 justify-center"
          color="primary"
          icon="i-lucide-arrow-right"
          trailing
          :disabled="!cart.length || disabled"
          :label="t('app.pos.next')"
          @click="emit('next')"
        />
      </div>
    </div>
  </section>
</template>
