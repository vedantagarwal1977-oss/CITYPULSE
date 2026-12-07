import { Outlet } from "react-router-dom";
import BottomNav from "./navigation/BottomNav";
import Navbar from "./navigation/Navbar";

function Layout() {
  return (
    <div className="min-h-screen bg-[var(--color-off-white)] text-[var(--color-text-primary)] antialiased">
      <Navbar />
      <main className="min-h-screen pb-20 lg:ml-[248px] lg:pb-8">
        <div className="mx-auto max-w-[1440px] px-4 py-5 sm:px-6 lg:px-8 lg:py-7">
          <Outlet />
        </div>
      </main>
      <BottomNav />
    </div>
  );
}

export default Layout;
