<script setup lang="ts">
import { formatMoney } from '~/composables/module/useModule'
import { productImageUrl } from '~/utils/pos/cart'

const props = defineProps<{
  product: Record<string, unknown>
  currency: string
  disabled?: boolean
}>()

const emit = defineEmits<{
  add: [product: Record<string, unknown>]
}>()

const { t } = useI18n()

const image = computed(() => productImageUrl(props.product))
const stock = computed(() => Number(props.product.quantity || 0))
const outOfStock = computed(() => stock.value <= 0)
const lowStock = computed(() => stock.value > 0 && stock.value <= 10)

const money = (value: unknown) => formatMoney(value, props.currency)

/** The sale price is per BASE unit — show the product's own base UOM, never
 *  a hardcoded unit (e.g. /m² only when the base UOM actually is m²). */
const baseUomLabel = computed(() => {
  const row = props.product as Record<string, unknown>
  return String(row.baseUomSymbol || row.baseUomCode || row.baseUom || '').trim() || 'unit'
})
</script>

<template>
  <article
    class="group flex flex-col overflow-hidden rounded-sm border border-default bg-default shadow-sm transition hover:shadow-md"
    :class="outOfStock || disabled ? 'opacity-60' : 'cursor-pointer'"
    @click="!outOfStock && !disabled && emit('add', product)"
  >
    <div class="relative aspect-[4/3] overflow-hidden bg-elevated">
      <img
        v-if="image"
        :src="image"
        :alt="String(product.name || '')"
        class="h-full w-full object-cover transition duration-200 group-hover:scale-[1.03]"
        loading="lazy"
      >
      <div
        v-else
        class="flex h-full w-full items-center justify-center text-muted"
      >
        <UIcon
name="i-lucide-package"
class="size-6 opacity-40" />
      </div>
      <span
        class="absolute left-1.5 top-1.5 rounded-sm px-1.5 py-0.5 text-[11px] font-medium tabular-nums"
        :class="outOfStock
          ? 'bg-error/90 text-white'
          : lowStock
            ? 'bg-warning text-white'
            : 'bg-default/90 text-toned shadow-sm'"
      >
        {{ t('app.pos.stock') }}: {{ stock }}
      </span>
    </div>

    <div class="flex flex-1 flex-col gap-1.5 p-2">
      <div class="min-w-0 flex-1">
        <p class="line-clamp-2 break-words text-sm font-semibold leading-snug text-highlighted" :title="String(product.name || '')">
          {{ product.name }}
        </p>
        <p class="break-all text-sm font-bold text-primary tabular-nums">
          {{ money(product.salePrice) }}<span class="text-xs font-medium text-muted">/{{ baseUomLabel }}</span>
        </p>
      </div>
      <UButton
        size="sm"
        color="primary"
        variant="solid"
        icon="i-lucide-plus"
        square
        class="w-full shrink-0 justify-center"
        :disabled="outOfStock || disabled"
        :aria-label="t('app.pos.addToCart')"
        @click.stop="emit('add', product)"
      />
    </div>
  </article>
</template>
