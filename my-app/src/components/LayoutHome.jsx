import { Outlet } from 'react-router-dom';
import Footer from './Footer.jsx';
import NavbarHome from "./NavbarHome.jsx";

function LayoutHome() {
    return (
        <div className="flex min-h-screen flex-col">
            <NavbarHome />
            <main className="flex-1">
                <Outlet />
            </main>
            <Footer />
        </div>
    );
}

export default LayoutHome;