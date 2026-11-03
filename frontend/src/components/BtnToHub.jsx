import { Link } from 'react-router-dom'
import MicrocontrollerPage from "../pages/MicrocontrollerPage.jsx";

function BtnToHub() {
    return (
        <section section id="BtnToHub" className="bg-gradient-to-br from-emerald-600 to-emerald-800">
            <div className="mx-auto flex max-w-7xl flex-col items-center px-6 py-20 text-center">
                <h1 className="text-4xl font-bold text-white md:text-5xl">
                    To Student HUB
                </h1>
                <p className="mt-4 max-w-xl text-emerald-100">
                    Check room conditions, browse campus events and find your way around.
                </p>

                <Link to="/Data-reading" className="mt-8">
                    <button className="rounded-full bg-white px-8 py-3 font-semibold text-emerald-700 shadow-lg transition hover:-translate-y-0.5 hover:bg-emerald-50 hover:shadow-xl focus:outline-none focus:ring-4 focus:ring-emerald-300">
                        Click here
                    </button>
                </Link>
            </div>
        </section>
    );
}

export default BtnToHub;