import { Outlet } from 'react-router-dom';
import Footer from './Footer.jsx';
import NavbarHub from "./NavbarHub.jsx";

function LayoutHub() {
    return (
        <div className="flex min-h-screen flex-col">
            <NavbarHub />
            <main className="flex-1">
                <Outlet />
            </main>
            <Footer />
        </div>
    );
}

export default LayoutHub;