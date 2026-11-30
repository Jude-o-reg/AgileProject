import { Link } from 'react-router-dom';

function Footer() {
    return (
        <footer className="border-t border-slate-200 bg-slate-900 text-slate-300">
            <div className="mx-auto flex max-w-7xl flex-col items-center justify-between gap-4 px-6 py-8 sm:flex-row">
                <p className="text-sm">
                    © 2026 MTU Student Hub.
                </p>
            </div>
        </footer>
    );
}

export default Footer;