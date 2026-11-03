import { Link } from 'react-router-dom';
import { Menu } from 'lucide-react';

const links = [
    { comp: "Room Data", reference: "/Data-reading" },
    { comp: "Events", reference: "/EventsPage" },
    { comp: "Map", reference: "/Map" },
];

function Navbar() {
    return (
        <header className="sticky top-0 z-50 border-b border-slate-200 bg-white">
            <nav className="mx-auto flex h-16 max-w-7xl items-center justify-between px-6">

                <div className="flex items-center gap-8">

                    <Link to="/" className="rounded-md border-2 border-slate-900 px-2 py-1 text-lg font-extrabold text-slate-900">
                        <Menu size={20} />
                    </Link>
                    <span className="text-xl font-bold tracking-tight text-slate-900">
                        MTU HUB
                    </span>
                    {/* NAVIGATION BUTTONS */}
                    <ul className="flex gap-6 text-sm font-medium text-slate-600">
                        {links.map((l) => (
                            <li key={l.comp}>
                                <Link
                                    to={l.reference}
                                    className="rounded-md px-3 py-2 transition-colors hover:bg-emerald-50 hover:text-emerald-600">
                                    {l.comp}
                                </Link>
                            </li>
                        ))}
                    </ul>

                </div>
            </nav>
        </header>
    );
}

export default Navbar;