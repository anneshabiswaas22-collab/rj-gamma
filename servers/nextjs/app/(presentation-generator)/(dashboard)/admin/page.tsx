import { requireAdminSession } from "@/utils/serverAuth";
import AdminPanel from "./AdminPanel";

export const metadata = {
  title: "Admin | RJ Gamma",
};

export default async function AdminPage() {
  await requireAdminSession();
  return <AdminPanel />;
}
