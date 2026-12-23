let items = $state<string[]>([]);

export function addItem(id: string) {
  items = [...items, id];
}

export function cartCount() {
  return items.length;
}
