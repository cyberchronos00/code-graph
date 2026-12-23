/** Sample enum used by `cg branches` / MCP `branches`. */
export enum OrderStatus {
  Pending,
  Paid,
  Shipped,
}

export function orderStatusLabel(status: OrderStatus): string {
  switch (status) {
    case OrderStatus.Pending:
      return "pending";
    case OrderStatus.Paid:
      return "paid";
    default:
      return "other";
  }
}

export function orderStatusKnown(status: OrderStatus): boolean {
  switch (status) {
    case OrderStatus.Pending:
    case OrderStatus.Paid:
    case OrderStatus.Shipped:
      return true;
  }
}
