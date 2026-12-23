import { redirect } from "@sveltejs/kit";

export const actions = {
  default: async () => {
    return { ok: true };
  },
  checkout: async () => {
    await fetch("/api/orders/", { method: "POST" });
    redirect(303, "/");
  }
};
