const details = [
    { label: 'Name', value: 'Mtu student HUB' },
    { label: 'Phone', value: '+353 21 000 0000' },
    { label: 'Location', value: 'MTU, Cork, Ireland' },
    { label: 'Hours', value: 'Mon–Fri, 9:00–17:30' },
];

function Contact() {
    return (
        <section id="contact" className="scroll-mt-20">
            <div className="mx-auto max-w-7xl px-6 py-20">
                <h2 className="text-3xl font-bold text-slate-900">Contact us</h2>

                <div className="mt-10 grid gap-10 md:grid-cols-2">
                    <dl className="space-y-5">
                        {details.map((d) => (
                            <div key={d.label}>
                                <dt className="text-sm font-semibold text-emerald-600">{d.label}</dt>
                                <dd className="text-slate-700">{d.value}</dd>
                            </div>
                        ))}
                    </dl>

                    <iframe
                        title="MTU Cork"
                        src="https://www.google.com/maps?q=51.8843,-8.5330&z=16&output=embed"
                        className="h-80 w-full rounded-2xl border border-slate-200 shadow-md md:h-full md:min-h-80"
                        loading="lazy"
                    />
                </div>
            </div>
        </section>
    );
}

export default Contact;