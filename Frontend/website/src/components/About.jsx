import homeImg from '../assets/home_page_img.jpg'
import home_page_img from '../assets/home_page_img.jpg'
function About() {
    return (
        <section id="about" className="scroll-mt-20 bg-white">
            <div className="mx-auto grid max-w-7xl items-center gap-12 px-6 py-20 md:grid-cols-2">
                <div>

                    <h2 className="mt-4 text-3xl font-bold text-slate-900 md:text-4xl">
                        About
                    </h2>
                    <div className="mt-2 h-1 w-16 rounded bg-emerald-500" />

                    <p className="mt-6 text-lg leading-relaxed text-slate-600">
                        The Student Hub is a website designed to support new and returning students by
                        providing easy access to campus information. Featuring real-time room monitoring
                        through noise and air quality sensors, an events section to discover campus activities,
                        and an interactive map to help students navigate campus facilities.
                    </p>

                    <p className="mt-6 text-lg leading-relaxed text-slate-600">
                        This applies to the MTU Cork Campus Alone
                    </p>
                </div>

                <div className="overflow-hidden rounded-2xl bg-emerald-50 shadow-lg ring-1 ring-slate-200">
                    <img
                        src={homeImg}
                        alt="AboutImage"
                        className="h-72 w-full object-cover md:h-96"
                    />
                </div>
            </div>
        </section>
    );
}

export default About;