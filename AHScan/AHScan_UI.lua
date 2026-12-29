-- AHScan · panel dentro del juego (/aht o /ahscan panel)
-- Muestra lo que la app del PC calcula y deja en AHScan_Data.lua (AHScanData): cartera, chollos,
-- histórico de 7 días de cada ítem e índice del mercado. Se actualiza al entrar al juego o con /reload.

local floor, format, max, min = math.floor, string.format, math.max, math.min

local GOLD   = "|TInterface\\MoneyFrame\\UI-GoldIcon:12:12:2:0|t"
local SILVER = "|TInterface\\MoneyFrame\\UI-SilverIcon:12:12:2:0|t"
local COPPER = "|TInterface\\MoneyFrame\\UI-CopperIcon:12:12:2:0|t"

local function Money(c)
    if not c then return "|cff888888-|r" end
    local neg = c < 0
    c = floor(math.abs(c) + 0.5)
    local g, s, k = floor(c / 10000), floor(c / 100) % 100, c % 100
    local parts = {}
    if g > 0 then parts[#parts + 1] = (BreakUpLargeNumbers and BreakUpLargeNumbers(g) or g) .. GOLD end
    if s > 0 then parts[#parts + 1] = s .. SILVER end
    if (k > 0 and g == 0) or #parts == 0 then parts[#parts + 1] = k .. COPPER end
    return (neg and "-" or "") .. table.concat(parts, " ")
end

local function Age(t)
    local s = time() - t
    if s < 3600 then return format("hace %d min", max(1, floor(s / 60))) end
    if s < 172800 then return format("hace %d h", floor(s / 3600)) end
    return format("hace %d días", floor(s / 86400))
end

local function Pct(x, dec)   -- x en %, con signo y color
    local col = x > 0.05 and "|cff5cc46a" or (x < -0.05 and "|cffe45b5b" or "|cffcccccc")
    return format("%s%+." .. (dec or 0) .. "f%%|r", col, x)
end

-- Ítem: "nombre;normal;mn;q;horaVenta;horaCompra;res24;res7;resTodo;serie24;serie7;serieTodo;desde"
-- res = "media,mín,cuándo,máx,cuándo,nºfotos"; serie = precios mínimos separados por comas (0 = sin dato).
local cache = {}
local function Nums(s)
    local t = {}
    for v in (s or ""):gmatch("[^,]+") do t[#t + 1] = tonumber(v) end
    return t
end
local function Item(id)
    if cache[id] then return cache[id] end
    local raw = AHScanData and AHScanData.items and AHScanData.items[id]
    if not raw then return nil end
    local f = { strsplit(";", raw) }
    local it = { id = id, n = f[1], nor = tonumber(f[2]), mn = tonumber(f[3]), q = tonumber(f[4]),
        vh = tonumber(f[5]), ch = tonumber(f[6]), desde = tonumber(f[13]), res = {}, s = {} }
    for i, k in ipairs({ "24h", "7d", "todo" }) do
        local r = Nums(f[6 + i])
        it.res[k] = { avg = r[1], lo = r[2], loT = r[3], hi = r[4], hiT = r[5], n = r[6] or 0 }
        it.s[k] = Nums(f[9 + i])
    end
    cache[id] = it
    return it
end

-- ---------------------------------------------------------------- ventana

local W, H = 560, 440
local ROW_H, ROWS = 18, 16
local panel, tabs, pages, current = nil, {}, {}, nil
local ShowItem   -- se define más abajo

local function Text(parent, size, r, g, b)
    local fs = parent:CreateFontString(nil, "OVERLAY", size == "big" and "GameFontNormalLarge"
        or (size == "small" and "GameFontHighlightSmall" or "GameFontHighlight"))
    if r then fs:SetTextColor(r, g, b) end
    fs:SetJustifyH("LEFT")
    return fs
end

-- Lista con columnas y rueda del ratón.
local function MakeList(parent, top, cols, nrows, onClick)
    local L = { rows = {}, data = {}, offset = 0, n = nrows or ROWS }
    local hdr = CreateFrame("Frame", nil, parent)
    hdr:SetPoint("TOPLEFT", 10, top)
    hdr:SetSize(W - 40, ROW_H)
    local x = 0
    for _, c in ipairs(cols) do
        local fs = Text(hdr, "small", 1, 0.82, 0)
        fs:SetPoint("LEFT", x, 0)
        fs:SetWidth(c.w)
        fs:SetJustifyH(c.right and "RIGHT" or "LEFT")
        fs:SetText(c.t)
        x = x + c.w + 6
    end
    for i = 1, L.n do
        local b = CreateFrame("Button", nil, parent)
        b:SetPoint("TOPLEFT", 10, top - ROW_H * i - 2)
        b:SetSize(W - 40, ROW_H)
        local bg = b:CreateTexture(nil, "BACKGROUND")
        bg:SetAllPoints()
        bg:SetColorTexture(1, 1, 1, i % 2 == 0 and 0.04 or 0)
        local hl = b:CreateTexture(nil, "HIGHLIGHT")
        hl:SetAllPoints()
        hl:SetColorTexture(0.35, 0.6, 1, 0.18)
        b.cells = {}
        local cx = 0
        for j, c in ipairs(cols) do
            local fs = Text(b, j == 1 and nil or "small")
            fs:SetPoint("LEFT", cx, 0)
            fs:SetWidth(c.w)
            fs:SetHeight(ROW_H)
            fs:SetJustifyH(c.right and "RIGHT" or "LEFT")
            fs:SetWordWrap(false)
            b.cells[j] = fs
            cx = cx + c.w + 6
        end
        b:SetScript("OnClick", function(self) if self.rec and onClick then onClick(self.rec) end end)
        b:SetScript("OnEnter", function(self)
            if self.rec and self.rec.tip then
                GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
                GameTooltip:SetText(self.rec.tip, 1, 1, 1, 1, true)
                GameTooltip:Show()
            end
        end)
        b:SetScript("OnLeave", function() GameTooltip:Hide() end)
        L.rows[i] = b
    end
    function L:Render()
        for i, b in ipairs(self.rows) do
            local rec = self.data[i + self.offset]
            b.rec = rec
            for j, fs in ipairs(b.cells) do fs:SetText(rec and rec[j] or "") end
            if rec then b:Show() else b:Hide() end
        end
    end
    function L:Set(data)
        self.data, self.offset = data or {}, 0
        self:Render()
    end
    parent:EnableMouseWheel(true)
    parent:SetScript("OnMouseWheel", function(_, d)
        L.offset = max(0, min(#L.data - L.n, L.offset - d * 3))
        L:Render()
    end)
    return L
end

-- Gráfico de barras: values = lista de números (0 = sin dato). mode "price" o "diverge".
local function MakeChart(parent, w, h, n)
    local C = CreateFrame("Frame", nil, parent)
    C:SetSize(w, h)
    local bg = C:CreateTexture(nil, "BACKGROUND")
    bg:SetAllPoints()
    bg:SetColorTexture(0, 0, 0, 0.35)
    C.mid = C:CreateTexture(nil, "BORDER")
    C.mid:SetColorTexture(1, 1, 1, 0.25)
    C.mid:SetHeight(1)
    C.mid:SetPoint("LEFT")
    C.mid:SetPoint("RIGHT")
    C.bars = {}
    local bw = w / n
    C.hiLbl = Text(C, "small", 0.7, 0.7, 0.7); C.hiLbl:SetPoint("TOPLEFT", C, "TOPRIGHT", 4, 0)
    C.loLbl = Text(C, "small", 0.7, 0.7, 0.7); C.loLbl:SetPoint("BOTTOMLEFT", C, "BOTTOMRIGHT", 4, 0)
    -- Gráfico de línea de precios: puntos unidos, empieza en el primer dato, rejilla con precios,
    -- línea de la media y fechas debajo. vals[i] = mínimo del tramo i (0 = sin dato);
    -- el tramo i empieza en t0 + (i-1)*step.
    C.lines, C.dots, C.grid, C.glbl, C.xlbl = {}, {}, {}, {}, {}
    C.empty = Text(C, "small", 0.6, 0.6, 0.6); C.empty:SetPoint("CENTER"); C.empty:SetText("Sin datos en este periodo")
    local function Pool(tbl, i, make)
        if not tbl[i] then tbl[i] = make() end
        tbl[i]:Show()
        return tbl[i]
    end
    function C:SetLine(vals, t0, step, datefmt, avg)
        for _, t in ipairs(self.bars) do t:Hide() end
        for _, pool in ipairs({ self.lines, self.dots, self.grid, self.glbl, self.xlbl }) do
            for _, o in ipairs(pool) do o:Hide() end
        end
        self.mid:Hide(); self.hiLbl:SetText(""); self.loLbl:SetText("")
        local pts = {}
        for i, v in ipairs(vals) do if v and v > 0 then pts[#pts + 1] = { i = i, v = v } end end
        self.empty:SetShown(#pts == 0)
        if #pts == 0 then return end
        local lo, hi = math.huge, -math.huge
        for _, p in ipairs(pts) do lo, hi = min(lo, p.v), max(hi, p.v) end
        if avg and avg > 0 then lo, hi = min(lo, avg), max(hi, avg) end
        -- Un anuncio absurdo (p. ej. 3 veces el precio normal) aplastaría el gráfico: se recorta
        -- y ese punto se pinta en rojo pegado arriba.
        local sorted = {}
        for k, p in ipairs(pts) do sorted[k] = p.v end
        table.sort(sorted)
        local med = sorted[floor((#sorted + 1) / 2)]
        local cap = med * 1.8
        if hi > cap then hi = max(cap, avg or 0) end
        if hi - lo < 1 then hi = hi + 1; lo = max(0, lo - 1) end
        local pad = (hi - lo) * 0.12
        lo, hi = max(0, lo - pad), hi + pad
        local first, last = pts[1].i, #vals
        local span = max(1, last - first)
        local L, R, B, T = 4, w - 4, 4, h - 4
        local function X(i) return L + (i - first) / span * (R - L) end
        local function Y(v) return min(T, B + (v - lo) / (hi - lo) * (T - B)) end
        -- rejilla: 3 líneas horizontales con su precio a la derecha
        for k = 0, 2 do
            local v = lo + pad + (hi - lo - 2 * pad) * k / 2
            local g = Pool(self.grid, k + 1, function()
                local t = self:CreateTexture(nil, "BORDER"); t:SetHeight(1); return t end)
            g:SetColorTexture(1, 1, 1, 0.08)
            g:ClearAllPoints()
            g:SetPoint("BOTTOMLEFT", self, "BOTTOMLEFT", 0, Y(v))
            g:SetPoint("BOTTOMRIGHT", self, "BOTTOMRIGHT", 0, Y(v))
            local fs = Pool(self.glbl, k + 1, function() return Text(self, "small", 0.65, 0.65, 0.65) end)
            fs:ClearAllPoints()
            fs:SetPoint("LEFT", self, "BOTTOMRIGHT", 4, Y(v))
            fs:SetText(Money(v))
        end
        -- media (azul)
        if avg and avg > 0 then
            local a = Pool(self.grid, 4, function()
                local t = self:CreateTexture(nil, "BORDER"); t:SetHeight(1); return t end)
            a:SetColorTexture(0.35, 0.66, 0.9, 0.55)
            a:ClearAllPoints()
            a:SetPoint("BOTTOMLEFT", self, "BOTTOMLEFT", 0, Y(avg))
            a:SetPoint("BOTTOMRIGHT", self, "BOTTOMRIGHT", 0, Y(avg))
        end
        -- línea entre puntos (si el cliente no tiene CreateLine, solo puntos)
        if self.CreateLine then
            for k = 2, #pts do
                local ln = Pool(self.lines, k - 1, function()
                    local l = self:CreateLine(nil, "ARTWORK"); l:SetThickness(2); return l end)
                ln:SetColorTexture(0.94, 0.70, 0.20, 0.9)
                ln:SetStartPoint("BOTTOMLEFT", self, X(pts[k - 1].i), Y(pts[k - 1].v))
                ln:SetEndPoint("BOTTOMLEFT", self, X(pts[k].i), Y(pts[k].v))
            end
        end
        local dot = #pts <= 60 and 4 or 2
        for k, p in ipairs(pts) do
            local d = Pool(self.dots, k, function() return self:CreateTexture(nil, "OVERLAY") end)
            local s = k == #pts and 7 or dot
            d:SetSize(s, s)
            d:ClearAllPoints()
            d:SetPoint("CENTER", self, "BOTTOMLEFT", X(p.i), Y(p.v))
            if p.v > hi then d:SetColorTexture(0.89, 0.36, 0.36, 1)
            elseif k == #pts then d:SetColorTexture(1, 1, 1, 1)
            else d:SetColorTexture(0.94, 0.70, 0.20, 1) end
        end
        -- fechas: inicio, mitad y final
        if t0 and step then
            local marks = { first, floor((first + last) / 2), last }
            local just = { "LEFT", "CENTER", "RIGHT" }
            for k, i in ipairs(marks) do
                local fs = Pool(self.xlbl, k, function() return Text(self, "small", 0.65, 0.65, 0.65) end)
                fs:ClearAllPoints()
                fs:SetPoint("TOP" .. (just[k] == "CENTER" and "" or just[k]), self, "BOTTOMLEFT", X(i), -2)
                fs:SetText(k == 3 and "ahora" or date(datefmt or "%d/%m", t0 + (i - 1) * step))
            end
        end
    end
    function C:SetValues(vals, mode, fmt)
        self.empty:Hide()
        for _, pool in ipairs({ self.lines, self.dots, self.grid, self.glbl, self.xlbl }) do
            for _, o in ipairs(pool) do o:Hide() end
        end
        -- Tantas barras como valores (24 h, 7 días o todo el histórico): se crean según hagan falta.
        bw = w / max(1, #vals)
        for i = #self.bars + 1, #vals do self.bars[i] = self:CreateTexture(nil, "ARTWORK") end
        for i, t in ipairs(self.bars) do
            t:SetWidth(max(1, bw - (bw >= 4 and 1 or 0)))
            if i > #vals then t:Hide() end
        end
        local lo, hi = math.huge, -math.huge
        for _, v in ipairs(vals) do
            if mode == "diverge" or v > 0 then lo, hi = min(lo, v), max(hi, v) end
        end
        if lo == math.huge then lo, hi = 0, 1 end
        local rawLo, rawHi = lo, hi
        if mode == "diverge" then
            local a = max(math.abs(lo), math.abs(hi), 1)
            lo, hi = -a, a
            self.mid:ClearAllPoints()
            self.mid:SetPoint("LEFT", 0, 0)
            self.mid:SetPoint("RIGHT", 0, 0)
            self.mid:Show()
        else
            local pad = (hi - lo) * 0.15 + 1
            lo, hi = max(0, lo - pad), hi + pad * 0.3
            self.mid:Hide()
        end
        for i, t in ipairs(self.bars) do
            local v = vals[i]
            t:ClearAllPoints()
            if not v or (mode ~= "diverge" and v <= 0) then
                t:Hide()
            elseif mode == "diverge" then
                local hh = max(1, math.abs(v) / (hi - lo) * h)
                if v >= 0 then
                    t:SetPoint("BOTTOMLEFT", self, "LEFT", (i - 1) * bw, 0)
                    t:SetColorTexture(0.36, 0.77, 0.42, 0.9)
                else
                    t:SetPoint("TOPLEFT", self, "LEFT", (i - 1) * bw, 0)
                    t:SetColorTexture(0.89, 0.36, 0.36, 0.9)
                end
                t:SetHeight(hh)
                t:Show()
            else
                t:SetPoint("BOTTOMLEFT", self, "BOTTOMLEFT", (i - 1) * bw, 0)
                t:SetHeight(max(1, (v - lo) / (hi - lo) * h))
                t:SetColorTexture(0.94, 0.70, 0.20, i == #vals and 1 or 0.75)
                t:Show()
            end
        end
        self.hiLbl:SetText(fmt and fmt(rawHi) or "")
        self.loLbl:SetText(fmt and fmt(rawLo) or "")
    end
    return C
end

-- ---------------------------------------------------------------- pestañas

local function PageCartera(p)
    p.head = Text(p); p.head:SetPoint("TOPLEFT", 12, -6); p.head:SetWidth(W - 40)
    p.list = MakeList(p, -46, {
        { t = "Ítem", w = 150 }, { t = "Uds", w = 40, right = true }, { t = "Compra", w = 62, right = true },
        { t = "Ahora", w = 62, right = true }, { t = "Objetivo", w = 62, right = true }, { t = "Qué hacer", w = 112 },
    }, 6, function(rec) ShowItem(rec.id) end)
    p.foot = Text(p, "small", 0.75, 0.75, 0.75); p.foot:SetPoint("TOPLEFT", 12, -190); p.foot:SetWidth(W - 40)
    p.Refresh = function()
        local D = AHScanData
        local inv, val = D.invertido or 0, D.valor or 0
        p.head:SetText(format("Oro libre %s   ·   Invertido %s   ·   Valdría %s   (%s)",
            Money(D.oro), Money(inv), Money(val), inv > 0 and Pct((val / inv - 1) * 100, 1) or "-"))
        local rows = {}
        for _, x in ipairs(D.cartera or {}) do
            local col = x.est == "vender" and "|cff5cc46a" or (x.est == "ojo" and "|cffe45b5b" or "|cffcccccc")
            local que = x.est == "vender" and "VENDER" or (x.est == "ojo" and "REVISAR" or "Esperar")
            rows[#rows + 1] = { x.n, x.q, Money(x.pc), Money(x.mn), Money(x.obj), col .. que .. "|r", id = x.id,
                tip = format("%s\n\nMínimo ahora %s · normal 48 h %s%s\nSi vendieras ya: %s (pagaste %s)\n\n%s",
                    x.n, Money(x.mn), Money(x.ref), x.mat and ("\nCoste de materiales (24 h) " .. Money(x.mat)) or "",
                    Money(x.val), Money(x.cost), x.acc) }
        end
        p.list:Set(rows)
        local mv = { format("|cffffd100Ganancia ya realizada: %s|r   ·   Últimos movimientos:",
            (D.realizada or 0) >= 0 and ("|cff5cc46a+" .. Money(D.realizada or 0) .. "|r") or Money(D.realizada)) }
        for i, h in ipairs(D.movimientos or {}) do
            if i > 6 then break end
            mv[#mv + 1] = format("%s  %s %d %s a %s%s", (h.f or ""):sub(6, 16),
                h.tipo == "venta" and "|cff5cc46aVenta|r" or "|cff5aa9e6Compra|r", h.q or 0, h.n or "?",
                Money(h.pc), h.gan and ("  →  " .. (h.gan >= 0 and "+" or "") .. Money(h.gan)) or "")
        end
        p.foot:SetText(table.concat(mv, "\n") .. "\n\n|cff888888Haz clic en una fila para ver su gráfico. La cartera "
            .. "cambia cuando apuntas algo en la app o con los botones de Discord; luego la app exporta y haces /reload.|r")
    end
end

local function PageChollos(p)
    p.head = Text(p, "small", 0.8, 0.8, 0.8); p.head:SetPoint("TOPLEFT", 12, -6); p.head:SetWidth(W - 40)
    p.list = MakeList(p, -36, {
        { t = "Ítem", w = 158 }, { t = "Mín", w = 60, right = true }, { t = "Normal", w = 60, right = true },
        { t = "Objetivo", w = 60, right = true }, { t = "Neto", w = 38, right = true }, { t = "Señal", w = 98 },
    }, ROWS, function(rec) ShowItem(rec.id) end)
    p.Refresh = function()
        local rows = {}
        local list = {}
        for _, x in ipairs(AHScanData.chollos or {}) do list[#list + 1] = x end
        table.sort(list, function(a, b)
            if (a.tipo == "coste") ~= (b.tipo == "coste") then return a.tipo == "coste" end
            return (a.gan or 0) > (b.gan or 0)
        end)
        local ncoste = 0
        for _, x in ipairs(list) do
            local fiable = x.tipo == "coste"
            if fiable then ncoste = ncoste + 1 end
            rows[#rows + 1] = { (fiable and "" or "|cff999999") .. x.n, Money(x.mn), Money(x.nor), Money(x.obj),
                Pct(x.neto), fiable and "|cff5cc46aBajo coste|r" or "|cff999999Caída (poco fiable)|r", id = x.id,
                tip = format("%s\n\n%s\nVende ≈%d/h · %d en venta · ganancia estimada %s%s", x.n, x.why, x.vh or 0,
                    x.q or 0, Money(x.gan), fiable and "" or
                    "\n\n|cffe45b5bOjo: comprar en estas caídas no ha funcionado mejor que al azar en el histórico.|r") }
        end
        p.head:SetText(format("%d oportunidades · |cff5cc46a%d bajo el coste de sus materiales|r (la señal fiable). "
            .. "Las grises son caídas de golpe: el backtest dice que no ganan.", #list, ncoste))
        p.list:Set(rows)
    end
end

local function PageBuscar(p)
    local eb = CreateFrame("EditBox", nil, p, "InputBoxTemplate")
    eb:SetSize(220, 20)
    eb:SetPoint("TOPLEFT", 18, -6)
    eb:SetAutoFocus(false)
    local hint = Text(p, "small", 0.6, 0.6, 0.6)
    hint:SetPoint("LEFT", eb, "RIGHT", 8, 0)
    hint:SetText("Escribe un nombre (en inglés) o pega un enlace de ítem")
    p.eb = eb

    local resF = CreateFrame("Frame", nil, p)
    resF:SetAllPoints()
    p.results = MakeList(resF, -32, { { t = "Resultados", w = 300 }, { t = "Mínimo", w = 80, right = true },
        { t = "En venta", w = 70, right = true } }, ROWS - 1, function(rec) ShowItem(rec.id) end)

    local det = CreateFrame("Frame", nil, p)
    det:SetAllPoints()
    det:Hide()
    det:SetScript("OnShow", function() resF:Hide() end)
    det:SetScript("OnHide", function() resF:Show() end)
    p.det = det
    det.name = Text(det, "big"); det.name:SetPoint("TOPLEFT", 12, -34); det.name:SetWidth(W - 40)
    det.l1 = Text(det); det.l1:SetPoint("TOPLEFT", 12, -58); det.l1:SetWidth(W - 40)
    det.l2 = Text(det, "small", 0.85, 0.85, 0.85); det.l2:SetPoint("TOPLEFT", 12, -78); det.l2:SetWidth(W - 40)
    det.l2:SetSpacing(3)
    det.period = "7d"
    det.pbtn = {}
    local PER = { { "24h", "24 h" }, { "7d", "7 días" }, { "todo", "Todo" } }
    for i, pp in ipairs(PER) do
        local b = CreateFrame("Button", nil, det, "UIPanelButtonTemplate")
        b:SetSize(70, 20)
        b:SetPoint("TOPLEFT", 12 + (i - 1) * 74, -136)
        b:SetText(pp[2])
        b:SetScript("OnClick", function() det.period = pp[1]; det.DrawChart() end)
        det.pbtn[pp[1]] = b
    end
    det.chart = MakeChart(det, 378, 100, 42)
    det.chart:SetPoint("TOPLEFT", 14, -162)
    det.cap = Text(det, "small", 0.6, 0.6, 0.6); det.cap:SetPoint("TOPLEFT", 14, -282)
    det.l3 = Text(det, "small", 0.85, 0.85, 0.85); det.l3:SetPoint("TOPLEFT", 12, -300); det.l3:SetWidth(W - 40)
    det.DrawChart = function()
        local it = det.it
        if not it then return end
        for k, b in pairs(det.pbtn) do
            if k == det.period then b:LockHighlight() else b:UnlockHighlight() end
        end
        local vals = it.s[det.period] or {}
        local step = ({ ["24h"] = 3600, ["7d"] = 4 * 3600, todo = 86400 })[det.period]
        local t0 = AHScanData.t - #vals * step
        local r = it.res[det.period]
        det.chart:SetLine(vals, t0, step, det.period == "24h" and "%Hh" or "%d/%m", r and r.avg)
        local caps = { ["24h"] = "Precio mínimo por horas · últimas 24 h",
            ["7d"] = "Precio mínimo cada 4 h · últimos 7 días",
            todo = format("Precio mínimo por días · desde el %s", it.desde and date("%d/%m", it.desde) or "?") }
        det.cap:SetText(caps[det.period] .. " · |cff5aa9e6línea azul = media|r · punto blanco = último")
    end
    det.back = CreateFrame("Button", nil, det, "UIPanelButtonTemplate")
    det.back:SetSize(80, 20); det.back:SetPoint("TOPRIGHT", -14, -6); det.back:SetText("Volver")
    det.back:SetScript("OnClick", function() det:Hide() end)

    local index
    local function Search(txt)
        det:Hide()
        local id = tonumber(txt:match("item:(%d+)") or txt:match("^%s*(%d+)%s*$") or "")
        if id and Item(id) then ShowItem(id) return end
        txt = strlower(txt:gsub("|c%x+|H.-|h%[(.-)%]|h|r", "%1"))
        if #txt < 2 then p.results:Set({}) return end
        if not index then
            index = {}
            for iid, raw in pairs(AHScanData.items or {}) do
                index[#index + 1] = { iid, strlower(raw:match("^[^;]*")) }
            end
        end
        local hits = {}
        for _, e in ipairs(index) do
            local pos = e[2]:find(txt, 1, true)
            if pos then hits[#hits + 1] = { e[1], pos == 1 and 0 or 1, #e[2] } end
        end
        table.sort(hits, function(a, b) if a[2] ~= b[2] then return a[2] < b[2] end return a[3] < b[3] end)
        local rows = {}
        for i = 1, min(60, #hits) do
            local it = Item(hits[i][1])
            rows[#rows + 1] = { it.n, Money(it.mn), it.q, id = it.id }
        end
        p.results:Set(rows)
    end
    eb:SetScript("OnTextChanged", function(self, user) if user then Search(self:GetText()) end end)
    eb:SetScript("OnEnterPressed", function(self) Search(self:GetText()); self:ClearFocus() end)
    eb:SetScript("OnEscapePressed", function(self) self:ClearFocus() end)

    p.ShowItem = function(id)
        local it = Item(id)
        if not it then return end
        det.it = it
        det.name:SetText(it.n)
        det.l1:SetText(format("Ahora: mínimo %s · lo normal %s · %d en venta", Money(it.mn), Money(it.nor), it.q or 0))
        local lines = {}
        for _, pp in ipairs({ { "24h", "24 h" }, { "7d", "7 días" }, { "todo", "Todo" } }) do
            local r = it.res[pp[1]]
            if r and r.n > 0 and r.avg and r.avg > 0 then
                lines[#lines + 1] = format("|cffffd100%s|r  media %s · mín %s |cff888888%s|r · máx %s "
                    .. "|cff888888%s|r · ahora %s", pp[2], Money(r.avg), Money(r.lo), date("%d/%m %Hh", r.loT),
                    Money(r.hi), date("%d/%m %Hh", r.hiT), Pct((it.mn / r.avg - 1) * 100))
            else
                lines[#lines + 1] = format("|cffffd100%s|r  |cff888888sin datos|r", pp[2])
            end
        end
        det.l2:SetText(table.concat(lines, "\n"))
        det.DrawChart()
        local extra = {}
        if it.vh and it.vh >= 0 then
            extra[#extra + 1] = format("Suele estar más caro a las |cff5cc46a%dh|r (buena hora para vender) y más barato "
                .. "a las |cffe45b5b%dh|r (para comprar).", it.vh, it.ch)
        else
            extra[#extra + 1] = "Aún no hay datos suficientes para saber su mejor hora."
        end
        for _, x in ipairs(AHScanData.cartera or {}) do
            if x.id == id then
                extra[#extra + 1] = format("|cffffd100Tienes %d|r compradas a %s · objetivo %s · %s", x.q, Money(x.pc),
                    Money(x.obj), x.acc)
            end
        end
        for _, x in ipairs(AHScanData.chollos or {}) do
            if x.id == id then extra[#extra + 1] = "Está en Chollos: " .. x.why end
        end
        det.l3:SetText(table.concat(extra, "\n"))
        det:Show()
    end
    p.Refresh = function() index = nil end
end

local function PageMercado(p)
    p.l1 = Text(p); p.l1:SetPoint("TOPLEFT", 12, -6); p.l1:SetWidth(W - 40)
    p.days = Text(p, "small", 0.85, 0.85, 0.85); p.days:SetPoint("TOPLEFT", 12, -28); p.days:SetWidth(W - 40)
    p.catT = Text(p, nil, 1, 0.82, 0); p.catT:SetPoint("TOPLEFT", 12, -56); p.catT:SetText("Por tipo (cambio al día)")
    p.cats = Text(p, "small"); p.cats:SetPoint("TOPLEFT", 12, -74); p.cats:SetWidth(W - 40); p.cats:SetSpacing(2)
    p.hT = Text(p, nil, 1, 0.82, 0); p.hT:SetPoint("TOPLEFT", 12, -186)
    p.hT:SetText("Precio según la hora del día (todo el mercado)")
    p.chart = MakeChart(p, 24 * 18, 90, 24)
    p.chart:SetPoint("TOPLEFT", 14, -206)
    p.hours = {}
    for h = 0, 23, 3 do
        local fs = Text(p, "small", 0.6, 0.6, 0.6)
        fs:SetPoint("TOPLEFT", p.chart, "BOTTOMLEFT", h * 18, -2)
        fs:SetText(h .. "h")
    end
    p.tip = Text(p, "small", 0.85, 0.85, 0.85); p.tip:SetPoint("TOPLEFT", 12, -316); p.tip:SetWidth(W - 40)
    p.Refresh = function()
        local m = AHScanData.mercado or {}
        local tend = (m.tend or 0) / 10
        local txt = tend <= -0.5 and "|cffe45b5bbajando|r" or (tend >= 0.5 and "|cff5cc46asubiendo|r" or "|cffccccccestable|r")
        p.l1:SetText(format("Mercado total (%d ítems): %s, %s al día", m.n or 0, txt, Pct(tend, 1)))
        local d = {}
        for _, x in ipairs(m.dias or {}) do d[#d + 1] = format("%s |cffffffff%.1f|r", x[1], x[2] / 10) end
        p.days:SetText("Índice por día (100 = precio normal): " .. table.concat(d, "  ·  "))
        local c = {}
        for _, x in ipairs(m.cats or {}) do
            c[#c + 1] = format("%s: %s   |cff888888(%d ítems)|r", x[1], Pct(x[2] / 10, 1), x[3])
        end
        p.cats:SetText(table.concat(c, "\n"))
        local vals, best, worst = {}, nil, nil
        for _, x in ipairs(m.horas or {}) do
            vals[x[1] + 1] = x[2] / 10
            if not best or x[2] > best[2] then best = x end
            if not worst or x[2] < worst[2] then worst = x end
        end
        for h = 1, 24 do vals[h] = vals[h] or 0 end
        p.chart:SetValues(vals, "diverge", function(v) return format("%+.1f%%", v) end)
        p.tip:SetText(best and format("Vende hacia las |cff5cc46a%dh|r y compra hacia las |cffe45b5b%dh|r. "
            .. "Con %d días de datos esto es orientativo.", best[1], worst[1], AHScanData.dias or 0) or "")
    end
end

-- ---------------------------------------------------------------- montaje

local function Select(name)
    current = name
    for n, pg in pairs(pages) do pg:SetShown(n == name) end
    for n, b in pairs(tabs) do
        if n == name then b:LockHighlight() else b:UnlockHighlight() end
    end
end

ShowItem = function(id)
    Select("Buscar")
    pages.Buscar.ShowItem(id)
end

local function Create()
    if panel then return end
    panel = CreateFrame("Frame", "AHScanPanel", UIParent, "BasicFrameTemplateWithInset")
    panel:SetSize(W, H)
    panel:SetPoint("CENTER")
    panel:SetFrameStrata("HIGH")
    panel:SetClampedToScreen(true)
    panel:SetMovable(true)
    panel:EnableMouse(true)
    panel:RegisterForDrag("LeftButton")
    panel:SetScript("OnDragStart", panel.StartMoving)
    panel:SetScript("OnDragStop", panel.StopMovingOrSizing)
    tinsert(UISpecialFrames, "AHScanPanel")   -- se cierra con Escape
    panel.title = panel:CreateFontString(nil, "OVERLAY", "GameFontHighlight")
    panel.title:SetPoint("TOP", 0, -5)

    local names = { "Cartera", "Chollos", "Buscar", "Mercado" }
    local labels = { Cartera = "Cartera", Chollos = "Chollos", Buscar = "Buscar ítem", Mercado = "Mercado y horas" }
    for i, n in ipairs(names) do
        local b = CreateFrame("Button", nil, panel, "UIPanelButtonTemplate")
        b:SetSize(128, 22)
        b:SetPoint("TOPLEFT", 12 + (i - 1) * 134, -28)
        b:SetText(labels[n])
        b:SetScript("OnClick", function() Select(n) end)
        tabs[n] = b
        local pg = CreateFrame("Frame", nil, panel)
        pg:SetPoint("TOPLEFT", 4, -54)
        pg:SetPoint("BOTTOMRIGHT", -4, 4)
        pages[n] = pg
    end
    PageCartera(pages.Cartera)
    PageChollos(pages.Chollos)
    PageBuscar(pages.Buscar)
    PageMercado(pages.Mercado)
    Select("Cartera")
end

local function Refresh()
    cache = {}
    local D = AHScanData
    panel.title:SetText(D and format("AHScan · datos de %s (%s) · %d fotos en %d días",
        date("%d/%m %H:%M", D.t), Age(D.t), D.fotos or 0, D.dias or 0) or "AHScan")
    if not D then return end
    for _, pg in pairs(pages) do if pg.Refresh then pg.Refresh() end end
end

function AHScanUI_Toggle(arg)
    if not AHScanData then
        print("|cff33ff99AHScan|r: no hay datos del PC. Abre la app y pulsa Exportar; luego /reload "
            .. "(la primera vez tras instalar, reinicia el juego).")
        return
    end
    Create()
    if panel:IsShown() and not arg then panel:Hide() return end
    Refresh()
    panel:Show()
    if arg and arg ~= "" then
        Select("Buscar")
        pages.Buscar.eb:SetText(arg)
        pages.Buscar.eb:GetScript("OnEnterPressed")(pages.Buscar.eb)
    end
end

-- ---------------------------------------------------------------- gráfico en el tooltip
-- Debajo del tooltip de un ítem: su precio de los últimos 7 días (de AHScan_Data.lua).
-- Se desactiva con /ahscan grafica.

local ttCharts = {}

local function TooltipChartFrame(tt)
    local f = ttCharts[tt]
    if f then return f end
    f = CreateFrame("Frame", nil, tt, BackdropTemplateMixin and "BackdropTemplate" or nil)
    f:SetSize(230, 86)
    f:SetFrameStrata("TOOLTIP")
    if f.SetBackdrop then
        f:SetBackdrop({ bgFile = "Interface\\Tooltips\\UI-Tooltip-Background",
            edgeFile = "Interface\\Tooltips\\UI-Tooltip-Border", tile = true, tileSize = 16, edgeSize = 14,
            insets = { left = 3, right = 3, top = 3, bottom = 3 } })
        f:SetBackdropColor(0.06, 0.06, 0.08, 0.95)
        f:SetBackdropBorderColor(0.5, 0.5, 0.55, 1)
    end
    f.title = Text(f, "small", 0.2, 1, 0.6)
    f.title:SetPoint("TOPLEFT", 8, -6)
    f.range = Text(f, "small", 0.75, 0.75, 0.75)
    f.range:SetPoint("TOPRIGHT", -8, -6)
    f.range:SetJustifyH("RIGHT")
    f.chart = MakeChart(f, 214, 52, 42)
    f.chart:SetPoint("TOPLEFT", 8, -22)
    f.foot = Text(f, "small", 0.6, 0.6, 0.6)
    f.foot:SetPoint("BOTTOMLEFT", 8, 4)
    tt:HookScript("OnHide", function() f:Hide() end)
    tt:HookScript("OnTooltipCleared", function() f:Hide() end)   -- al pasar a otro ítem sin precio
    ttCharts[tt] = f
    return f
end

function AHScanUI_TooltipChart(tt, id)
    if tt ~= GameTooltip and tt ~= ItemRefTooltip then return end
    if AHScanDB and AHScanDB.tooltipGrafica == false then return end
    local it = id and Item(id)
    local f = ttCharts[tt]
    if not it or not it.s["7d"] then
        if f then f:Hide() end
        return
    end
    f = TooltipChartFrame(tt)
    local vals = it.s["7d"]
    local r = it.res["7d"]
    local n = 0
    for _, v in ipairs(vals) do if v > 0 then n = n + 1 end end
    if n < 2 then f:Hide() return end
    f.chart:SetLine(vals, AHScanData.t - #vals * 4 * 3600, 4 * 3600, "%d/%m", r and r.avg)
    -- compacto: sin precios de la rejilla ni fechas (no caben)
    for _, o in ipairs(f.chart.glbl) do o:Hide() end
    for _, o in ipairs(f.chart.xlbl) do o:Hide() end
    f.title:SetText("Precio · 7 días")
    if r and r.avg and r.avg > 0 then
        f.range:SetText(format("%s – %s", Money(r.lo), Money(r.hi)))
        f.foot:SetText(format("media %s · ahora %s", Money(r.avg), Pct((it.mn / r.avg - 1) * 100)))
    else
        f.range:SetText(""); f.foot:SetText("")
    end
    f:ClearAllPoints()
    f:SetPoint("TOPLEFT", tt, "BOTTOMLEFT", 0, 2)
    f:SetWidth(max(230, tt:GetWidth()))
    f:Show()
end

-- ---------------------------------------------------------------- botón del minimapa
-- Clic izquierdo: panel (/aht). Clic derecho: ventana del escáner (/ahscan). Arrastrar: moverlo por el borde.

local mini

local function MiniPos()
    local a = math.rad((AHScanDB and AHScanDB.minimapa and AHScanDB.minimapa.angulo) or 215)
    local r = (Minimap:GetWidth() / 2) + 5
    mini:ClearAllPoints()
    mini:SetPoint("CENTER", Minimap, "CENTER", math.cos(a) * r, math.sin(a) * r)
end

local function CreateMinimapButton()
    if mini or not Minimap then return end
    AHScanDB = AHScanDB or {}
    AHScanDB.minimapa = AHScanDB.minimapa or {}
    mini = CreateFrame("Button", "AHScanMinimapButton", Minimap)
    mini:SetSize(31, 31)
    mini:SetFrameStrata("MEDIUM")
    mini:SetFrameLevel(8)
    mini:RegisterForClicks("LeftButtonUp", "RightButtonUp")
    mini:RegisterForDrag("LeftButton")
    mini:SetHighlightTexture("Interface\\Minimap\\UI-Minimap-ZoomButton-Highlight")
    local icon = mini:CreateTexture(nil, "BACKGROUND")
    icon:SetTexture("Interface\\Icons\\INV_Misc_Coin_01")
    icon:SetSize(20, 20)
    icon:SetPoint("TOPLEFT", 7, -5)
    icon:SetTexCoord(0.07, 0.93, 0.07, 0.93)
    local border = mini:CreateTexture(nil, "OVERLAY")
    border:SetTexture("Interface\\Minimap\\MiniMap-TrackingBorder")
    border:SetSize(53, 53)
    border:SetPoint("TOPLEFT")
    mini:SetScript("OnClick", function(_, btn)
        if IsShiftKeyDown() then
            AHScanUI_FarmToggle()
        elseif btn == "RightButton" then
            if AHScan_ToggleWindow then AHScan_ToggleWindow() end
        else
            AHScanUI_Toggle()
        end
    end)
    mini:SetScript("OnDragStart", function(self)
        self:SetScript("OnUpdate", function()
            local mx, my = Minimap:GetCenter()
            local cx, cy = GetCursorPosition()
            local s = Minimap:GetEffectiveScale()
            AHScanDB.minimapa.angulo = math.deg(math.atan2(cy / s - my, cx / s - mx))
            MiniPos()
        end)
    end)
    mini:SetScript("OnDragStop", function(self) self:SetScript("OnUpdate", nil) end)
    mini:SetScript("OnEnter", function(self)
        GameTooltip:SetOwner(self, "ANCHOR_LEFT")
        GameTooltip:AddLine("AHScan")
        local D = AHScanData
        if D then
            GameTooltip:AddLine(format("Datos de %s (%s)", date("%d/%m %H:%M", D.t), Age(D.t)), 0.8, 0.8, 0.8)
            if D.invertido and D.invertido > 0 then
                GameTooltip:AddDoubleLine("Cartera", format("%s → %s", Money(D.invertido), Money(D.valor)), 1, 0.82, 0, 1, 1, 1)
            end
            local nv = 0
            for _, x in ipairs(D.cartera or {}) do if x.est == "vender" then nv = nv + 1 end end
            if nv > 0 then GameTooltip:AddLine(format("%d posición(es) para VENDER", nv), 0.36, 0.77, 0.42) end
        end
        GameTooltip:AddLine(" ")
        GameTooltip:AddLine("|cffffffffClic|r: panel (cartera, chollos, buscar, mercado)", 0.7, 0.7, 0.7)
        GameTooltip:AddLine("|cffffffffClic derecho|r: ventana del escáner", 0.7, 0.7, 0.7)
        GameTooltip:AddLine("|cffffffffMayús+clic|r: contador de farmeo (/farm)", 0.7, 0.7, 0.7)
        local f = AHScanDB and AHScanDB.farm
        if f and f.activo then GameTooltip:AddLine("Farmeo: grabando", 0.36, 0.77, 0.42) end
        GameTooltip:AddLine("|cffffffffArrastrar|r: moverlo · /ahscan minimapa lo oculta", 0.7, 0.7, 0.7)
        GameTooltip:Show()
    end)
    mini:SetScript("OnLeave", function() GameTooltip:Hide() end)
    MiniPos()
    mini:SetShown(not AHScanDB.minimapa.oculto)
end

function AHScanUI_MinimapToggle()
    CreateMinimapButton()
    AHScanDB.minimapa.oculto = not AHScanDB.minimapa.oculto
    mini:SetShown(not AHScanDB.minimapa.oculto)
    print("|cff33ff99AHScan|r: botón del minimapa " .. (AHScanDB.minimapa.oculto and "oculto (vuelve con /ahscan minimapa)." or "visible."))
end

local loader = CreateFrame("Frame")
loader:RegisterEvent("PLAYER_LOGIN")
loader:SetScript("OnEvent", CreateMinimapButton)

SLASH_AHSCANPANEL1 = "/aht"
SlashCmdList["AHSCANPANEL"] = function(msg)
    msg = (msg or ""):match("^%s*(.-)%s*$")
    AHScanUI_Toggle(msg ~= "" and msg or nil)
end

-- ---------------------------------------------------------------- contador de farmeo (/farm)
-- Cuenta lo que lootéas (botín, despellejar, monedas) mientras está activo y lo valora:
-- ítems al precio mínimo de la subasta (menos el 5%) o al vendedor si eso da más / no hay precio.
-- Se guarda en AHScanDB.farm (sobrevive a /reload); al reiniciar, la sesión pasa a AHScanDB.farmHist.

local farmF
local CORTE = 0.95

local function FarmDB()
    AHScanDB = AHScanDB or {}
    local f = AHScanDB.farm
    if not f then
        f = { activo = false, seg = 0, cobre = 0, items = {}, nombres = {}, kills = 0 }
        AHScanDB.farm = f
    end
    f.items, f.nombres = f.items or {}, f.nombres or {}
    return f
end

local function FarmSeconds(f)
    return (f.seg or 0) + ((f.activo and f.t0) and (time() - f.t0) or 0)
end

local function GetInfo(id)
    local fn = (C_Item and C_Item.GetItemInfo) or GetItemInfo
    if not fn then return end
    return fn(id)
end

-- Valor de 1 unidad: (cobre, origen) con origen "subasta" o "vendedor".
local function UnitValue(id)
    local _, _, quality, _, _, _, _, _, _, _, sell = GetInfo(id)
    local vendor = sell or 0
    local ah
    local it = Item(id)
    if it then ah = it.mn end
    if not ah and AHScan_LastPrice then
        ah = AHScan_LastPrice(id)
    end
    if quality == 0 then ah = nil end                    -- grises: solo vendedor
    if ah and ah * CORTE > vendor then return ah * CORTE, "subasta" end
    return vendor, "vendedor"
end

local function FarmTotals(f)
    local subasta, vendedor, filas = 0, 0, {}
    for id, n in pairs(f.items) do
        local v, src = UnitValue(id)
        local tot = v * n
        if src == "subasta" then subasta = subasta + tot else vendedor = vendedor + tot end
        filas[#filas + 1] = { id = id, n = n, v = tot, src = src }
    end
    table.sort(filas, function(a, b) return a.v > b.v end)
    return subasta, vendedor, filas
end

local function Duration(s)
    local h, m = floor(s / 3600), floor(s / 60) % 60
    if h > 0 then return format("%dh %02dm", h, m) end
    return format("%dm %02ds", m, s % 60)
end

-- Patrones del cliente (en el idioma que sea) para el chat de botín y de dinero.
local function ToPattern(fmt)
    if not fmt then return nil end
    local p = fmt:gsub("([%(%)%.%+%-%*%?%[%]%^%$])", "%%%1")
    p = p:gsub("%%s", "(.+)"):gsub("%%d", "(%%d+)")
    return "^" .. p .. "$"
end
local LOOT_PATS = {}
for _, g in ipairs({ "LOOT_ITEM_SELF_MULTIPLE", "LOOT_ITEM_SELF", "LOOT_ITEM_PUSHED_SELF_MULTIPLE",
                     "LOOT_ITEM_PUSHED_SELF", "LOOT_ITEM_CREATED_SELF_MULTIPLE" }) do
    local p = ToPattern(_G[g])
    if p and not g:find("CREATED") and not g:find("PUSHED") then LOOT_PATS[#LOOT_PATS + 1] = p end
end
local function AmountPat(fmt, fallback)
    return ((fmt or fallback):gsub("%%d", "(%%d+)"))
end
local GOLD_P   = AmountPat(GOLD_AMOUNT, "%d Gold")
local SILVER_P = AmountPat(SILVER_AMOUNT, "%d Silver")
local COPPER_P = AmountPat(COPPER_AMOUNT, "%d Copper")

local function FarmRefresh()
    if not farmF or not farmF:IsShown() then return end
    local f = FarmDB()
    local s = FarmSeconds(f)
    local subasta, vendedor, filas = FarmTotals(f)
    local total = (f.cobre or 0) + subasta + vendedor
    local horas = s / 3600
    farmF.estado:SetText(f.activo and "|cff5cc46aGRABANDO|r" or "|cffaaaaaaen pausa|r")
    farmF.boton:SetText(f.activo and "Pausar" or (s > 0 and "Seguir" or "Empezar"))
    local L = {}
    L[#L + 1] = format("Tiempo  |cffffffff%s|r     Bichos  |cffffffff%d|r", Duration(s), f.kills or 0)
    L[#L + 1] = "Monedas  " .. Money(f.cobre or 0)
    L[#L + 1] = "Botín (subasta, -5%)  " .. Money(subasta)
    L[#L + 1] = "Botín (vendedor)  " .. Money(vendedor)
    L[#L + 1] = "|cffffd100Total  " .. Money(total) .. "|r"
    if horas > 0.01 then
        L[#L + 1] = "|cffffd100Oro/hora  " .. Money(total / horas) .. "|r"
            .. (f.kills and f.kills > 0 and ("   ·  por bicho " .. Money(total / f.kills)) or "")
    else
        L[#L + 1] = "Oro/hora  -"
    end
    L[#L + 1] = " "
    for i = 1, min(8, #filas) do
        local r = filas[i]
        local name = f.nombres[r.id] or GetInfo(r.id) or ("#" .. r.id)
        L[#L + 1] = format("%s |cffaaaaaax%d|r  %s%s", name, r.n, Money(r.v),
            r.src == "vendedor" and " |cff888888(v)|r" or "")
    end
    if #filas > 8 then L[#L + 1] = format("|cff888888... y %d ítems más|r", #filas - 8) end
    farmF.body:SetText(table.concat(L, "\n"))
    farmF:SetHeight(farmF.body:GetStringHeight() + 70)
end

local function FarmSet(on)
    local f = FarmDB()
    if on and not f.activo then
        f.activo, f.t0 = true, time()
        f.inicio = f.inicio or time()
    elseif not on and f.activo then
        f.seg = FarmSeconds(f)
        f.activo, f.t0 = false, nil
    end
    local b = _G.AHScanFarmMinimapButton
    if b and b.icon then b.icon:SetDesaturated(not f.activo) end
    FarmRefresh()
end

local function FarmReset()
    local f = FarmDB()
    local s = FarmSeconds(f)
    if s > 60 then
        local subasta, vendedor = FarmTotals(f)
        AHScanDB.farmHist = AHScanDB.farmHist or {}
        table.insert(AHScanDB.farmHist, 1, { inicio = f.inicio, fin = time(), seg = s, cobre = f.cobre or 0,
            subasta = floor(subasta), vendedor = floor(vendedor), kills = f.kills or 0, items = f.items,
            zona = f.zona })
        while #AHScanDB.farmHist > 30 do table.remove(AHScanDB.farmHist) end
    end
    local keep = { pos = f.pos, visible = f.visible, miniAngulo = f.miniAngulo, miniOculto = f.miniOculto }
    AHScanDB.farm = nil
    local nf = FarmDB()
    for k, v in pairs(keep) do nf[k] = v end
    local b = _G.AHScanFarmMinimapButton
    if b and b.icon then b.icon:SetDesaturated(true) end
    FarmRefresh()
    print("|cff33ff99AHScan|r: sesión de farmeo reiniciada" .. (s > 60 and " (la anterior queda guardada)." or "."))
end

local function FarmCreate()
    if farmF then return end
    farmF = CreateFrame("Frame", "AHScanFarmFrame", UIParent, "BackdropTemplate")
    farmF:SetSize(300, 200)
    farmF:SetPoint("RIGHT", UIParent, "RIGHT", -220, 60)
    farmF:SetFrameStrata("MEDIUM")
    farmF:SetMovable(true)
    farmF:EnableMouse(true)
    farmF:RegisterForDrag("LeftButton")
    farmF:SetClampedToScreen(true)
    farmF:SetScript("OnDragStart", farmF.StartMoving)
    farmF:SetScript("OnDragStop", function(self)
        self:StopMovingOrSizing()
        local p, _, rp, x, y = self:GetPoint()
        FarmDB().pos = { p, rp, x, y }
    end)
    if farmF.SetBackdrop then
        farmF:SetBackdrop({ bgFile = "Interface\\Tooltips\\UI-Tooltip-Background",
            edgeFile = "Interface\\Tooltips\\UI-Tooltip-Border", edgeSize = 14,
            insets = { left = 3, right = 3, top = 3, bottom = 3 } })
        farmF:SetBackdropColor(0.05, 0.05, 0.07, 0.9)
    end
    local pos = FarmDB().pos
    if pos then farmF:ClearAllPoints(); farmF:SetPoint(pos[1], UIParent, pos[2], pos[3], pos[4]) end
    local title = Text(farmF, nil, 1, 0.82, 0)
    title:SetPoint("TOPLEFT", 10, -9)
    title:SetText("AHScan · Farmeo")
    farmF.estado = Text(farmF, "small")
    farmF.estado:SetPoint("TOPRIGHT", -28, -11)
    local close = CreateFrame("Button", nil, farmF, "UIPanelCloseButton")
    close:SetPoint("TOPRIGHT", 2, 2)
    -- El clic por defecto pasa por HideUIPanel (marco protegido): en combate lo bloquea. Ocultar sin más.
    close:SetScript("OnClick", function() farmF:Hide() end)
    close:SetScale(0.8)
    farmF.body = Text(farmF, "small")
    farmF.body:SetPoint("TOPLEFT", 10, -30)
    farmF.body:SetWidth(280)
    farmF.body:SetSpacing(2)
    farmF.boton = CreateFrame("Button", nil, farmF, "UIPanelButtonTemplate")
    farmF.boton:SetSize(90, 20)
    farmF.boton:SetPoint("BOTTOMLEFT", 10, 8)
    farmF.boton:SetScript("OnClick", function() FarmSet(not FarmDB().activo) end)
    local reset = CreateFrame("Button", nil, farmF, "UIPanelButtonTemplate")
    reset:SetSize(90, 20)
    reset:SetPoint("LEFT", farmF.boton, "RIGHT", 6, 0)
    reset:SetText("Reiniciar")
    reset:SetScript("OnClick", FarmReset)
    farmF.elapsed = 0
    farmF:SetScript("OnUpdate", function(self, dt)
        self.elapsed = self.elapsed + dt
        if self.elapsed >= 1 then self.elapsed = 0; FarmRefresh() end
    end)
    farmF:SetScript("OnShow", FarmRefresh)
    farmF:SetScript("OnHide", function() FarmDB().visible = false end)
end

function AHScanUI_FarmToggle(arg)
    FarmCreate()
    arg = arg and arg:lower() or ""
    if arg == "on" or arg == "start" then FarmSet(true); farmF:Show(); FarmDB().visible = true; return end
    if arg == "off" or arg == "stop" or arg == "pausa" then FarmSet(false); return end
    if arg == "reset" then FarmReset(); return end
    if farmF:IsShown() then farmF:Hide() else farmF:Show(); FarmDB().visible = true end
end

-- Botón propio en el minimapa: clic = ventana, clic derecho = grabar/pausar, arrastrar = moverlo.
-- El icono sale en color mientras graba y en gris en pausa.
local farmMini

local function FarmMiniPos()
    local cfg = FarmDB()
    local a = math.rad(cfg.miniAngulo or 250)
    local r = (Minimap:GetWidth() / 2) + 5
    farmMini:ClearAllPoints()
    farmMini:SetPoint("CENTER", Minimap, "CENTER", math.cos(a) * r, math.sin(a) * r)
end

local function FarmMiniUpdate()
    if farmMini then farmMini.icon:SetDesaturated(not FarmDB().activo) end
end

local function FarmMiniCreate()
    if farmMini or not Minimap then return end
    farmMini = CreateFrame("Button", "AHScanFarmMinimapButton", Minimap)
    farmMini:SetSize(31, 31)
    farmMini:SetFrameStrata("MEDIUM")
    farmMini:SetFrameLevel(8)
    farmMini:RegisterForClicks("LeftButtonUp", "RightButtonUp")
    farmMini:RegisterForDrag("LeftButton")
    farmMini:SetHighlightTexture("Interface\\Minimap\\UI-Minimap-ZoomButton-Highlight")
    local icon = farmMini:CreateTexture(nil, "BACKGROUND")
    icon:SetTexture("Interface\\Icons\\INV_Misc_Pelt_Bear_01")
    icon:SetSize(20, 20)
    icon:SetPoint("TOPLEFT", 7, -5)
    icon:SetTexCoord(0.07, 0.93, 0.07, 0.93)
    farmMini.icon = icon
    local border = farmMini:CreateTexture(nil, "OVERLAY")
    border:SetTexture("Interface\\Minimap\\MiniMap-TrackingBorder")
    border:SetSize(53, 53)
    border:SetPoint("TOPLEFT")
    farmMini:SetScript("OnClick", function(_, btn)
        if btn == "RightButton" then
            FarmSet(not FarmDB().activo)
            print("|cff33ff99AHScan|r: farmeo " .. (FarmDB().activo and "grabando." or "en pausa."))
        else
            AHScanUI_FarmToggle()
        end
        FarmMiniUpdate()
    end)
    farmMini:SetScript("OnDragStart", function(self)
        self:SetScript("OnUpdate", function()
            local mx, my = Minimap:GetCenter()
            local cx, cy = GetCursorPosition()
            local s = Minimap:GetEffectiveScale()
            FarmDB().miniAngulo = math.deg(math.atan2(cy / s - my, cx / s - mx))
            FarmMiniPos()
        end)
    end)
    farmMini:SetScript("OnDragStop", function(self) self:SetScript("OnUpdate", nil) end)
    farmMini:SetScript("OnEnter", function(self)
        local f = FarmDB()
        local s = FarmSeconds(f)
        local subasta, vendedor = FarmTotals(f)
        local total = (f.cobre or 0) + subasta + vendedor
        GameTooltip:SetOwner(self, "ANCHOR_LEFT")
        GameTooltip:AddLine("AHScan · Farmeo")
        GameTooltip:AddLine(f.activo and "Grabando" or (s > 0 and "En pausa" or "Sin empezar"),
            f.activo and 0.36 or 0.7, f.activo and 0.77 or 0.7, f.activo and 0.42 or 0.7)
        if s > 0 then
            GameTooltip:AddDoubleLine("Tiempo", Duration(s), 0.55, 0.78, 1, 1, 1, 1)
            GameTooltip:AddDoubleLine("Bichos", tostring(f.kills or 0), 0.55, 0.78, 1, 1, 1, 1)
            GameTooltip:AddDoubleLine("Total", Money(total), 0.55, 0.78, 1, 1, 1, 1)
            if s >= 36 then GameTooltip:AddDoubleLine("Oro/hora", Money(total * 3600 / s), 1, 0.82, 0, 1, 1, 1) end
        end
        GameTooltip:AddLine(" ")
        GameTooltip:AddLine("|cffffffffClic|r: ventana · |cffffffffClic derecho|r: grabar / pausar", 0.7, 0.7, 0.7)
        GameTooltip:AddLine("|cffffffffArrastrar|r: moverlo · /farm minimapa lo oculta", 0.7, 0.7, 0.7)
        GameTooltip:Show()
    end)
    farmMini:SetScript("OnLeave", function() GameTooltip:Hide() end)
    FarmMiniPos()
    FarmMiniUpdate()
    farmMini:SetShown(not FarmDB().miniOculto)
end

local farmTagged, farmTaggedN = {}, 0
-- En mazmorras el cliente puede dar valores "secretos": un addon no puede leerlos, compararlos ni usarlos de clave.
local function Secreto(v)
    return issecretvalue ~= nil and issecretvalue(v)
end
local farmEv = CreateFrame("Frame")
farmEv:RegisterEvent("PLAYER_LOGIN")
farmEv:RegisterEvent("CHAT_MSG_LOOT")
farmEv:RegisterEvent("CHAT_MSG_MONEY")
-- Forever no deja a los addons registrar COMBAT_LOG_EVENT_UNFILTERED (sale "AHScan has been blocked"):
-- los bichos se cuentan por cadáveres lootéados (cada GUID una vez, aunque luego lo despellejes).
farmEv:RegisterEvent("LOOT_OPENED")
farmEv:SetScript("OnEvent", function(_, event, msg, ...)
    if event == "PLAYER_LOGIN" then
        local f = FarmDB()
        FarmMiniCreate()
        if f.activo or f.visible then FarmCreate(); farmF:Show() end
        return
    end
    local f = AHScanDB and AHScanDB.farm
    if not f or not f.activo then return end
    if Secreto(msg) then return end
    if event == "CHAT_MSG_LOOT" then
        for _, p in ipairs(LOOT_PATS) do
            local link, n = msg:match(p)
            if link then
                local id = tonumber(link:match("item:(%d+)"))
                if id then
                    f.items[id] = (f.items[id] or 0) + (tonumber(n) or 1)
                    f.nombres[id] = link:match("%[(.-)%]") or f.nombres[id]
                    f.zona = GetZoneText and GetZoneText() or f.zona
                end
                break
            end
        end
    elseif event == "CHAT_MSG_MONEY" then
        local g = tonumber(msg:match(GOLD_P)) or 0
        local s = tonumber(msg:match(SILVER_P)) or 0
        local c = tonumber(msg:match(COPPER_P)) or 0
        f.cobre = (f.cobre or 0) + g * 10000 + s * 100 + c
    elseif event == "LOOT_OPENED" then
        local guid
        if GetLootSourceInfo and GetNumLootItems and GetNumLootItems() > 0 then
            guid = GetLootSourceInfo(1)
        end
        if Secreto(guid) then return end   -- no se sabe qué cadáver es: no se cuenta
        if not guid then
            local muerto = UnitExists("target") and UnitIsDead("target")
            if Secreto(muerto) or not muerto then return end
            guid = UnitGUID("target")
            if Secreto(guid) then return end
        end
        if guid and guid:find("^Creature") and not farmTagged[guid] then
            farmTaggedN = farmTaggedN + 1
            if farmTaggedN > 500 then farmTagged, farmTaggedN = {}, 1 end
            farmTagged[guid] = true
            f.kills = (f.kills or 0) + 1
        end
    end
end)

SLASH_AHSCANFARM1 = "/farm"
SLASH_AHSCANFARM2 = "/ahfarm"
SlashCmdList["AHSCANFARM"] = function(msg)
    msg = (msg or ""):match("^%s*(.-)%s*$")
    if msg:lower() == "minimapa" then
        FarmMiniCreate()
        local f = FarmDB()
        f.miniOculto = not f.miniOculto
        farmMini:SetShown(not f.miniOculto)
        print("|cff33ff99AHScan|r: icono de farmeo " .. (f.miniOculto and "oculto (vuelve con /farm minimapa)." or "visible."))
        return
    end
    AHScanUI_FarmToggle(msg)
end
