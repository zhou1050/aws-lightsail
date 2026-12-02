export const MAX_BATCH_SIZE = 50

export function batchNames(prefix: string, start: number, count: number): string[] {
  if (!/^[a-zA-Z0-9][a-zA-Z0-9-]*$/.test(prefix) ||
      !Number.isInteger(start) || start < 1 || start > 999999 ||
      !Number.isInteger(count) || count < 2 || count > MAX_BATCH_SIZE) {
    return []
  }
  const names = Array.from({ length: count }, (_, index) =>
    prefix + String(start + index).padStart(2, '0'),
  )
  return names.every((name) => name.length <= 64) ? names : []
}

export async function runBatch<Item, T>(
  items: Item[],
  execute: (item: Item) => Promise<T>,
  onResult: (index: number, result: PromiseSettledResult<T>) => void,
  concurrency = 3,
) {
  if (!Number.isInteger(concurrency) || concurrency < 1 || concurrency > 10) throw new Error('并发数需为 1–10 的整数')
  let next = 0
  const worker = async () => {
    while (next < items.length) {
      const index = next++
      let result: PromiseSettledResult<T>
      try {
        result = { status: 'fulfilled', value: await execute(items[index]) }
      } catch (reason) {
        result = { status: 'rejected', reason }
      }
      onResult(index, result)
    }
  }
  await Promise.all(Array.from({ length: Math.min(items.length, concurrency) }, worker))
}
