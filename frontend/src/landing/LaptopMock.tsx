import React from 'react';

/** Decorative, CSS-only preview of the dashboard on a tilted laptop. Hidden from assistive tech. */
export const LaptopMock: React.FC = () => (
  <div aria-hidden="true" className="relative mx-auto w-full max-w-[640px] [perspective:1600px]">
    <div className="origin-center [transform:rotateY(-14deg)_rotateX(10deg)_rotateZ(-7deg)]">
      <div className="rounded-[22px] border-[7px] border-[#1b1b1d] bg-[#1b1b1d] shadow-[0_40px_90px_rgba(0,0,0,0.7)]">
        <div className="overflow-hidden rounded-[14px] bg-white">
          <div className="flex items-center justify-between border-b border-[#E4E4E4] px-4 py-2">
            <span className="flex items-center gap-1.5 text-[10px] font-semibold text-slate-900">
              <span className="h-3.5 w-3.5 rounded bg-[#2AA3F0]" /> Paysplit
            </span>
            <span className="flex gap-3 text-[8px] text-slate-500">
              <b className="border-b-2 border-[#24A0ED] pb-0.5 font-semibold text-slate-900">Dashboard</b>
              <span>Transactions</span>
              <span>Destination</span>
              <span>Split Rules</span>
            </span>
            <span className="h-4 w-10 rounded-md border border-[#E4E4E4]" />
          </div>
          <div className="h-24 bg-gradient-to-br from-[#031425] to-black p-4">
            <p className="mt-9 text-[13px] font-medium text-white">Good Afternoon, Paul!</p>
          </div>
          <div className="grid grid-cols-4 gap-2 p-3">
            <div>
              <p className="text-[7px] text-slate-500">Salary Account Balance</p>
              <p className="mt-1 text-[15px] font-bold text-slate-900">₦850,000</p>
            </div>
            {[
              ['Split Allocation', '₦612,500'],
              ['Total in Wallets', '₦1,610,000'],
              ['Next Split Run', 'Nov 25, 2026'],
            ].map(([t, v]) => (
              <div key={t} className="rounded-lg bg-gradient-to-b from-[#EAF5FF] to-white p-2">
                <p className="text-[7px] text-slate-600">{t}</p>
                <p className="mt-2 text-[10px] font-semibold text-slate-900">{v}</p>
              </div>
            ))}
          </div>
          <div className="grid grid-cols-[2fr_1fr] gap-2 p-3 pt-0">
            <div className="rounded-lg border border-[#E4E4E4] p-2">
              <p className="text-[7px] text-slate-600">Salary Allocation &amp; Split Cash Flow</p>
              <div className="mt-2 flex h-16 items-end gap-1.5">
                {[34, 20, 46, 28, 58, 16, 52, 30, 18].map((h, i) => (
                  <span key={i} className="flex-1 rounded-t bg-gradient-to-b from-[#2AA3F0] to-[#D6ECFC]" style={{ height: `${h}%` }} />
                ))}
              </div>
            </div>
            <div className="flex items-center justify-center rounded-lg border border-[#E4E4E4]">
              <span className="flex h-14 w-14 items-center justify-center rounded-full border-[5px] border-[#2AA3F0] border-r-black text-[7px] font-semibold">
                ₦237,500
              </span>
            </div>
          </div>
        </div>
      </div>
      <div className="mx-auto h-3 w-[104%] -translate-x-[2%] rounded-b-[18px] bg-gradient-to-b from-[#3a3a3d] to-[#151517]" />
    </div>
  </div>
);
