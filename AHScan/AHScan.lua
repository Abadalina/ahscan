-- AHScan: histórico de precios de la casa de subastas (casa de subastas moderna, C_AuctionHouse).
--
-- Comandos:
--   /ahscan                 abre/cierra la ventana de AHScan
--   /ahscan completo        escaneo completo (el servidor solo lo permite cada 15 min)
--   /ahscan lista           escanea solo los ítems de tu lista (no tiene espera)
--   /ahscan lista add X     añade un ítem (mejor con shift+clic en su enlace; también vale el ID)
--   /ahscan lista quitar X  quita un ítem de la lista
--   /ahscan lista ver       muestra la lista
--   /ahscan estado          cuántos escaneos hay guardados
--   /ahscan inventario      guarda ya lo que llevas en bolsas (y banco, si está abierto)
--   /ahscan tooltip         activa/desactiva el precio al pasar el ratón por un ítem
--   /ahscan limpiar         borra los escaneos guardados (hazlo DESPUÉS de exportar)
--   /ahscan parar           cancela el escaneo en curso
--
-- Los datos se escriben en WTF\...\SavedVariables\AHScan.lua al hacer /reload o al cerrar sesión.

local ADDON_NAME = ...

local REPLICATE_COOLDOWN = 15 * 60 -- el servidor solo da el volcado completo cada 15 min
local REPLICATE_TIMEOUT = 300      -- segundos esperando el volcado completo
local CHUNK = 500                  -- subastas procesadas por fotograma (evita congelar el juego)
local MAX_RETRIES = 5              -- pasadas extra para subastas cuyos datos aún no estaban cargados
local SEARCH_TIMEOUT = 10          -- segundos esperando la respuesta de un ítem de la lista
local MAX_MORE = 30                -- peticiones de "más resultados" por ítem de la lista

-- Id del servidor, sacado del GUID del personaje ("Player-<servidor>-<id>").
function AHScan_ServerId()
    local guid = UnitGUID and UnitGUID("player")
    return guid and guid:match("^Player%-(%d+)%-") or nil
end

-- Nombre del reino. Desde el 21-nov GetRealmName() devuelve "" en Forever: entonces se usa
-- "Servidor <id>" (del GUID), para no mezclar personajes de reinos distintos con el mismo nombre.
-- El exportador del PC traduce el servidor de tu personaje principal a su reino de verdad.
function AHScan_Realm()
    local r = GetRealmName and GetRealmName() or ""
    if (not r or r == "") and GetNormalizedRealmName then r = GetNormalizedRealmName() or "" end
    if r and r ~= "" then return r end
    local id = AHScan_ServerId()
    return id and ("Servidor " .. id) or "?"
end

local driver = CreateFrame("Frame")
-- Diagnóstico: si el juego bloquea una acción de AHScan, apunta cuál (chat + AHScanDB.bloqueos).
local blockWatch = CreateFrame("Frame")
blockWatch:RegisterEvent("ADDON_ACTION_BLOCKED")
blockWatch:RegisterEvent("ADDON_ACTION_FORBIDDEN")
blockWatch:SetScript("OnEvent", function(_, event, addon, func)
    if addon ~= "AHScan" then return end
    local msg = ("%s %s: %s"):format(date("%H:%M:%S"), event, tostring(func))
    DEFAULT_CHAT_FRAME:AddMessage("|cffff5555AHScan bloqueado|r " .. msg)
    if AHScanDB then
        AHScanDB.bloqueos = AHScanDB.bloqueos or {}
        table.insert(AHScanDB.bloqueos, 1, msg)
        while #AHScanDB.bloqueos > 10 do table.remove(AHScanDB.bloqueos) end
    end
end)

local scan = nil
local button = nil
local win = nil
local RefreshWindow -- se define más abajo
local unsaved = 0   -- escaneos hechos en esta sesión que aún no están en el archivo

-- Los mensajes van al registro de la ventana; al chat solo si la ventana está cerrada.
local logLines = {}
local function Print(msg)
    logLines[#logLines + 1] = date("|cff888888%H:%M|r ") .. msg
    while #logLines > 5 do table.remove(logLines, 1) end
    if win and win:IsShown() then
        RefreshWindow()
    else
        print("|cff33ff99AHScan|r " .. msg)
    end
end

local function SetButtonText() end -- el progreso ahora se ve en la ventana

local function AuctionHouseOpen()
    return AuctionHouseFrame and AuctionHouseFrame:IsShown()
end

local function ItemName(itemId, fallback)
    return (C_Item.GetItemNameByID and C_Item.GetItemNameByID(itemId)) or fallback or ""
end

-- Acumulación de datos ------------------------------------------------------

local function Entry(itemId, name)
    local e = scan.acc[itemId]
    if not e then
        e = { name = name, prices = {}, qty = 0, auctions = 0 }
        scan.acc[itemId] = e
    end
    if (not e.name or e.name == "") and name then e.name = name end
    return e
end

local function AddAuction(itemId, name, count, unitPrice)
    local e = Entry(itemId, name)
    e.auctions = e.auctions + 1
    e.qty = e.qty + count
    if unitPrice and unitPrice > 0 then
        e.prices[#e.prices + 1] = { unitPrice, count }
    end
    scan.read = scan.read + 1
end

-- Precio mínimo y mediana por unidad (la mediana pondera por unidades, no por subastas).
local function Summarize(e)
    local p = e.prices
    if #p == 0 then return nil, nil end
    table.sort(p, function(a, b) return a[1] < b[1] end)
    local total = 0
    for i = 1, #p do total = total + p[i][2] end
    local half, run, median = total / 2, 0, p[#p][1]
    for i = 1, #p do
        run = run + p[i][2]
        if run >= half then median = p[i][1]; break end
    end
    return floor(p[1][1] + 0.5), floor(median + 0.5)
end

local function Finish()
    local items, n = {}, 0
    for id, e in pairs(scan.acc) do
        local mn, md = Summarize(e)
        items[id] = { n = e.name or ItemName(id), m = mn, d = md, q = e.qty, a = e.auctions }
        n = n + 1
    end
    local t = time()
    -- Último precio de cada ítem para el tooltip (no se borra con /ahscan limpiar ni al exportar).
    local precios = AHScanDB.precios
    for id, it in pairs(items) do
        if it.m then precios[id] = { it.m, it.d, it.q, t } end
    end
    table.insert(AHScanDB.scans, {
        t = t,
        fecha = date("%Y-%m-%d", t),
        hora = date("%H:%M:%S", t),
        reino = AHScan_Realm(),
        srv = AHScan_ServerId(),
        faccion = UnitFactionGroup("player") or "",
        tipo = scan.mode,
        items = items,
    })
    unsaved = unsaved + 1
    local seg = floor(GetTime() - scan.started + 0.5)
    AHScanDB.ultimo = {
        fecha = date("%Y-%m-%d", t), hora = date("%H:%M:%S", t),
        tipo = scan.mode, items = n, subastas = scan.read, seg = seg,
    }
    Print(("|cff00ff00Escaneo %s guardado|r: %d ítems, %d subastas en %ds. Pulsa Guardar para escribirlo en disco.")
        :format(scan.mode, n, scan.read, seg))
    scan = nil
    SetButtonText()
end

local function Cancel(reason)
    if scan then
        Print("Escaneo cancelado" .. (reason and (": " .. reason) or "") .. ". No se ha guardado nada.")
        scan = nil
        SetButtonText()
    end
end

local function NewScan(mode)
    return { mode = mode, acc = {}, read = 0, skipped = 0, started = GetTime() }
end

-- Escaneo completo (ReplicateItems) -----------------------------------------

local function ReadReplicate(i, force)
    local name, _, count, _, _, _, _, _, _, buyout, _, _, _, _, _, _, itemId, hasAll =
        C_AuctionHouse.GetReplicateItemInfo(i)
    if not itemId or not C_Item.DoesItemExistByID(itemId) then
        return true -- fallo conocido de la API: entradas sin ítem; se ignoran
    end
    if not hasAll and not force then
        C_Item.RequestLoadItemDataByID(itemId)
        return false
    end
    count = (count and count > 0) and count or 1
    local unit = (buyout and buyout > 0) and (buyout / count) or nil
    AddAuction(itemId, name or ItemName(itemId), count, unit)
    return true
end

local function StartFull()
    if scan then Print("Ya hay un escaneo en curso (/ahscan parar para cancelarlo)."); return end
    if not AuctionHouseOpen() then Print("Abre primero la casa de subastas."); return end

    local wait = REPLICATE_COOLDOWN - (time() - (AHScanDB.lastReplicate or 0))
    if wait > 0 then
        Print(("El escaneo completo solo se puede hacer cada 15 min. Faltan %d:%02d. Mientras tanto puedes usar /ahscan lista.")
            :format(floor(wait / 60), wait % 60))
        return
    end

    scan = NewScan("completo")
    scan.phase = "waitReplicate"
    AHScanDB.lastReplicate = time()
    SetButtonText("Esperando...")
    Print("Escaneo completo pedido al servidor. Puede tardar un poco y congelar el juego unos segundos.")
    C_AuctionHouse.ReplicateItems()
end

local function StepFullRead()
    local stop = math.min(scan.index + CHUNK - 1, scan.total - 1)
    for i = scan.index, stop do
        if not ReadReplicate(i, false) then scan.missing[#scan.missing + 1] = i end
    end
    scan.index = stop + 1
    SetButtonText(("%d%%"):format(scan.total > 0 and floor(100 * scan.index / scan.total) or 100))
    if scan.index >= scan.total then
        if #scan.missing > 0 then
            scan.phase = "retryWait"
            scan.waitUntil = GetTime() + 1.5
        else
            Finish()
        end
    end
end

local function StepRetry()
    scan.retries = scan.retries + 1
    local last = scan.retries >= MAX_RETRIES
    local still = {}
    for _, i in ipairs(scan.missing) do
        if not ReadReplicate(i, last) then still[#still + 1] = i end
    end
    scan.missing = still
    if #still > 0 and not last then
        scan.waitUntil = GetTime() + 1.5
    else
        Finish()
    end
end

-- Escaneo de la lista (búsqueda por ítem) -----------------------------------

local SORTS = { { sortOrder = Enum.AuctionHouseSortOrder.Price, reverseSort = false } }

local function NextListItem()
    scan.qi = scan.qi + 1
    scan.attempts = 0
    scan.moreCount = 0
    if scan.qi > #scan.queue then
        Finish()
    else
        scan.phase = "prepare"
        scan.prepSince = GetTime()
        SetButtonText(("%d/%d"):format(scan.qi, #scan.queue))
    end
end

local function CurrentItem()
    return scan.queue[scan.qi]
end

local function ReadCommodity(itemId)
    local q = CurrentItem()
    Entry(itemId, ItemName(itemId, q.name))
    for i = 1, C_AuctionHouse.GetNumCommoditySearchResults(itemId) do
        local r = C_AuctionHouse.GetCommoditySearchResultInfo(itemId, i)
        if r and r.quantity and r.quantity > 0 then
            AddAuction(itemId, nil, r.quantity, r.unitPrice)
        end
    end
end

local function ReadItems(itemKey)
    local q = CurrentItem()
    Entry(q.id, ItemName(q.id, q.name))
    for i = 1, C_AuctionHouse.GetNumItemSearchResults(itemKey) do
        local r = C_AuctionHouse.GetItemSearchResultInfo(itemKey, i)
        if r and r.itemKey and r.itemKey.itemID == q.id then
            AddAuction(q.id, nil, (r.quantity and r.quantity > 0) and r.quantity or 1, r.buyoutAmount)
        end
    end
end

-- Sin resultados tras reintentar: se guarda el ítem con 0 unidades (útil para el histórico).
local function GiveUpItem()
    local q = CurrentItem()
    Entry(q.id, ItemName(q.id, q.name))
    NextListItem()
end

local function StartList()
    if scan then Print("Ya hay un escaneo en curso (/ahscan parar para cancelarlo)."); return end
    if not AuctionHouseOpen() then Print("Abre primero la casa de subastas."); return end

    local queue = {}
    for _, it in ipairs(AHScanDB.lista) do
        if not it.id and it.name then
            it.id = C_Item.GetItemInfoInstant(it.name)
        end
        if it.id then
            queue[#queue + 1] = it
        else
            Print("No sé qué ítem es '" .. tostring(it.name) .. "'. Quítalo y vuelve a añadirlo con shift+clic en su enlace.")
        end
    end
    if #queue == 0 then
        Print("Tu lista está vacía. Añade ítems con /ahscan lista add y shift+clic en el enlace del ítem.")
        return
    end

    scan = NewScan("lista")
    scan.queue = queue
    scan.qi = 0
    Print(("Escaneando %d ítems de tu lista."):format(#queue))
    NextListItem()
end

local function StepList(now)
    local phase = scan.phase
    if phase == "prepare" then
        local q = CurrentItem()
        scan.itemKey = C_AuctionHouse.MakeItemKey(q.id)
        -- Hay que esperar a que el juego tenga la info del ítem, si no la búsqueda se ignora.
        if C_AuctionHouse.GetItemKeyInfo(scan.itemKey) and C_AuctionHouse.IsThrottledMessageSystemReady() then
            scan.phase = "waitSearch"
            scan.sentAt = now
            C_AuctionHouse.SendSearchQuery(scan.itemKey, SORTS, true)
        elseif now - scan.prepSince > SEARCH_TIMEOUT then
            GiveUpItem()
        end
    elseif phase == "waitSearch" then
        if now - scan.sentAt > SEARCH_TIMEOUT then
            scan.attempts = scan.attempts + 1
            if scan.attempts < 2 then
                scan.phase = "prepare"
                scan.prepSince = now
            else
                GiveUpItem()
            end
        end
    elseif phase == "more" then
        if C_AuctionHouse.IsThrottledMessageSystemReady() then
            scan.phase = "waitSearch"
            scan.sentAt = now
            scan.moreCount = scan.moreCount + 1
            if scan.kind == "commodity" then
                C_AuctionHouse.RequestMoreCommoditySearchResults(CurrentItem().id)
            else
                C_AuctionHouse.RequestMoreItemSearchResults(scan.itemKey)
            end
        end
    end
end

local function OnSearchResults(kind, has, full)
    if not has then
        scan.attempts = scan.attempts + 1
        if scan.attempts < 2 then
            scan.phase = "prepare"
            scan.prepSince = GetTime()
        else
            GiveUpItem()
        end
        return
    end
    if not full and scan.moreCount < MAX_MORE then
        scan.kind = kind
        scan.phase = "more"
        return
    end
    if kind == "commodity" then
        ReadCommodity(CurrentItem().id)
    else
        ReadItems(scan.itemKey)
    end
    NextListItem()
end

-- Bucle principal -----------------------------------------------------------

driver:SetScript("OnUpdate", function()
    if not scan then return end
    local now = GetTime()
    local phase = scan.phase

    if phase == "waitReplicate" then
        if now - scan.started > REPLICATE_TIMEOUT then
            Cancel("el servidor no respondió (si Auctionator hizo un escaneo completo hace poco, espera 15 min)")
        end
    elseif phase == "readAll" then
        StepFullRead()
    elseif phase == "retryWait" then
        if now >= scan.waitUntil then StepRetry() end
    elseif scan.mode == "lista" then
        StepList(now)
    end
end)

-- Ventana de AHScan ---------------------------------------------------------

local function FullScanWait()
    return math.max(0, REPLICATE_COOLDOWN - (time() - (AHScanDB.lastReplicate or 0)))
end

local function NewText(parent, font, y, color)
    local fs = parent:CreateFontString(nil, "OVERLAY", font)
    fs:SetPoint("TOPLEFT", 16, y)
    fs:SetPoint("RIGHT", parent, "RIGHT", -16, 0)
    fs:SetJustifyH("LEFT")
    if color then fs:SetTextColor(unpack(color)) end
    return fs
end

local function NewButton(parent, text, x, onClick)
    local b = CreateFrame("Button", nil, parent, "UIPanelButtonTemplate")
    b:SetSize(84, 22)
    b:SetPoint("BOTTOMLEFT", x, 12)
    b:SetText(text)
    b:SetScript("OnClick", onClick)
    return b
end

local function PlaceWindow()
    win:ClearAllPoints()
    local p = AHScanDB.winPos
    if p then
        win:SetPoint(p[1], UIParent, p[2], p[3], p[4])
    elseif AuctionHouseFrame and AuctionHouseFrame:IsShown() then
        win:SetPoint("TOPLEFT", AuctionHouseFrame, "TOPRIGHT", 6, 0)
    else
        win:SetPoint("CENTER")
    end
end

local function CreateWindow()
    if win then return end
    win = CreateFrame("Frame", "AHScanWindow", UIParent, "BasicFrameTemplateWithInset")
    win:SetSize(300, 350)
    win:SetFrameStrata("HIGH")
    win:SetClampedToScreen(true)
    win:SetMovable(true)
    win:EnableMouse(true)
    win:RegisterForDrag("LeftButton")
    win:SetScript("OnDragStart", win.StartMoving)
    win:SetScript("OnDragStop", function(self)
        self:StopMovingOrSizing()
        local point, _, relPoint, x, y = self:GetPoint()
        AHScanDB.winPos = { point, relPoint, x, y }
    end)
    win:Hide()
    tinsert(UISpecialFrames, "AHScanWindow") -- se cierra con Escape

    local title = win.TitleText or win:CreateFontString(nil, "OVERLAY", "GameFontHighlight")
    if not win.TitleText then title:SetPoint("TOP", 0, -5) end
    title:SetText("AHScan")

    win.status = NewText(win, "GameFontNormal", -34)

    local bar = CreateFrame("StatusBar", nil, win)
    bar:SetPoint("TOPLEFT", 16, -56)
    bar:SetPoint("RIGHT", win, "RIGHT", -16, 0)
    bar:SetHeight(16)
    bar:SetStatusBarTexture("Interface\\TargetingFrame\\UI-StatusBar")
    bar:SetStatusBarColor(0.2, 0.7, 0.2)
    bar:SetMinMaxValues(0, 1)
    local bg = bar:CreateTexture(nil, "BACKGROUND")
    bg:SetAllPoints()
    bg:SetColorTexture(0, 0, 0, 0.5)
    bar.text = bar:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    bar.text:SetPoint("CENTER")
    win.bar = bar

    win.cooldown = NewText(win, "GameFontHighlightSmall", -82)
    win.saved    = NewText(win, "GameFontHighlightSmall", -98)
    win.lastHdr  = NewText(win, "GameFontNormalSmall", -120)
    win.lastHdr:SetText("Último escaneo")
    win.last     = NewText(win, "GameFontHighlightSmall", -136)
    win.logHdr   = NewText(win, "GameFontNormalSmall", -170)
    win.logHdr:SetText("Registro")
    win.log      = NewText(win, "GameFontHighlightSmall", -186)
    win.log:SetJustifyV("TOP")
    win.log:SetPoint("BOTTOM", win, "BOTTOM", 0, 92)
    win.log:SetWordWrap(true)

    win.btnFull = NewButton(win, "Completo", 14, function() StartFull() end)
    win.btnList = NewButton(win, "Lista", 108, function() StartList() end)
    win.btnStop = NewButton(win, "Parar", 202, function() Cancel() end)

    -- Guardar = /reload: el juego solo escribe el archivo de WTF al recargar o salir.
    win.btnSave = NewButton(win, "Guardar en disco (/reload)", 14, function() ReloadUI() end)
    win.btnSave:SetSize(272, 22)
    win.btnSave:ClearAllPoints()
    win.btnSave:SetPoint("BOTTOMLEFT", 14, 38)
    win.btnSave:SetScript("OnEnter", function(self)
        GameTooltip:SetOwner(self, "ANCHOR_TOP")
        GameTooltip:AddLine("Recarga la interfaz para que los escaneos se escriban en el archivo", 1, 1, 1, true)
        GameTooltip:AddLine("(los escaneos guardados NO se borran)", 0.7, 0.7, 0.7)
        GameTooltip:Show()
    end)
    win.btnSave:SetScript("OnLeave", GameTooltip_Hide)

    -- Interruptor del escaneo automático al abrir la subasta.
    local auto = CreateFrame("CheckButton", nil, win, "UICheckButtonTemplate")
    auto:SetSize(24, 24)
    auto:SetPoint("BOTTOMLEFT", 12, 62)
    auto.label = auto:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    auto.label:SetPoint("LEFT", auto, "RIGHT", 2, 0)
    auto.label:SetText("Escanear solo al abrir la subasta")
    auto:SetScript("OnClick", function(self)
        AHScanDB.autoScan = self:GetChecked() and true or false
        Print(AHScanDB.autoScan and "Escaneo automático activado." or "Escaneo automático desactivado.")
    end)
    auto:SetScript("OnEnter", function(self)
        GameTooltip:SetOwner(self, "ANCHOR_TOP")
        GameTooltip:AddLine("Al abrir la casa de subastas, si el escaneo completo está disponible,", 1, 1, 1, true)
        GameTooltip:AddLine("empieza solo. No se repite mientras la tengas abierta.", 1, 1, 1, true)
        GameTooltip:Show()
    end)
    auto:SetScript("OnLeave", GameTooltip_Hide)
    win.auto = auto

    win.btnFull:SetScript("OnEnter", function(self)
        GameTooltip:SetOwner(self, "ANCHOR_TOP")
        GameTooltip:AddLine("Escaneo completo de la casa de subastas (cada 15 min)", 1, 1, 1)
        GameTooltip:Show()
    end)
    win.btnFull:SetScript("OnLeave", GameTooltip_Hide)
    win.btnList:SetScript("OnEnter", function(self)
        GameTooltip:SetOwner(self, "ANCHOR_TOP")
        GameTooltip:AddLine("Escanea solo los ítems de tu lista", 1, 1, 1)
        GameTooltip:AddLine("/ahscan lista add + shift+clic en un ítem", 0.7, 0.7, 0.7)
        GameTooltip:Show()
    end)
    win.btnList:SetScript("OnLeave", GameTooltip_Hide)

    local acc = 0
    win:SetScript("OnUpdate", function(_, dt)
        acc = acc + dt
        if acc >= 0.25 then acc = 0; RefreshWindow() end
    end)
    win:SetScript("OnShow", function() RefreshWindow() end)
    -- Si la cierras con la X o Escape, no se vuelve a abrir sola hasta que pulses el botón AHScan.
    win:SetScript("OnHide", function(self)
        if not self.autoHiding then AHScanDB.autoOpen = false end
    end)
end

-- Todos los escaneos hechos: los que ya tiene la app del PC más los del juego aún sin exportar.
local function TotalScans()
    local D = AHScanData or {}
    local n, hasta = D.escaneos or 0, D.escaneosHasta or 0
    for _, s in ipairs(AHScanDB.scans) do
        if (s.t or 0) > hasta then n = n + 1 end
    end
    return n
end

function RefreshWindow()
    if not win or not win:IsShown() then return end
    local bar = win.bar

    -- Estado y progreso
    if not scan then
        win.status:SetText("Estado: |cffaaaaaaInactivo|r")
        bar:SetValue(0); bar.text:SetText("")
    elseif scan.phase == "waitReplicate" then
        local s = floor(GetTime() - scan.started)
        win.status:SetText("Estado: |cffffff00Esperando al servidor...|r")
        bar:SetValue(0.05); bar.text:SetText(("%ds"):format(s))
    elseif scan.phase == "readAll" then
        win.status:SetText("Estado: |cffffff00Procesando subastas|r")
        local f = scan.total > 0 and scan.index / scan.total or 1
        bar:SetValue(f); bar.text:SetText(("%d / %d  (%d%%)"):format(scan.index, scan.total, floor(f * 100)))
    elseif scan.phase == "retryWait" then
        win.status:SetText(("Estado: |cffffff00Cargando datos de ítems (pasada %d/%d)|r"):format(scan.retries + 1, MAX_RETRIES))
        bar:SetValue(1); bar.text:SetText(("%d pendientes"):format(#scan.missing))
    elseif scan.mode == "lista" and scan.queue then
        local q = scan.queue[scan.qi]
        win.status:SetText("Estado: |cffffff00Lista|r — " .. ((q and q.name) or ""))
        local f = (scan.qi - 1) / #scan.queue
        bar:SetValue(f); bar.text:SetText(("%d / %d"):format(scan.qi, #scan.queue))
    end

    -- Disponibilidad del escaneo completo
    local wait = FullScanWait()
    if wait > 0 then
        win.cooldown:SetText(("Escaneo completo: |cffff9900en %d:%02d|r"):format(floor(wait / 60), wait % 60))
    else
        win.cooldown:SetText("Escaneo completo: |cff00ff00disponible|r")
    end
    win.saved:SetText(("En el juego: %d   ·   |cffaaaaaaTotales: %d|r   ·   Lista: %d"):format(#AHScanDB.scans, TotalScans(), #AHScanDB.lista))

    -- Último escaneo
    local u = AHScanDB.ultimo
    if not u and #AHScanDB.scans > 0 then
        -- Escaneos hechos antes de que existiera la ventana: se calcula el resumen una vez.
        local s = AHScanDB.scans[#AHScanDB.scans]
        local n, subs = 0, 0
        for _, it in pairs(s.items or {}) do n = n + 1; subs = subs + (it.a or 0) end
        u = { fecha = s.fecha, hora = s.hora, tipo = s.tipo, items = n, subastas = subs }
        AHScanDB.ultimo = u
    end
    if u then
        win.last:SetText(("%s %s (%s)\n%d ítems · %d subastas%s"):format(
            u.fecha, u.hora, u.tipo, u.items or 0, u.subastas or 0,
            u.seg and (" · " .. u.seg .. "s") or ""))
    else
        win.last:SetText("|cffaaaaaaTodavía ninguno|r")
    end

    win.log:SetText(table.concat(logLines, "\n"))

    -- Botones
    local open = AuctionHouseOpen()
    win.btnFull:SetEnabled(not scan and open and wait == 0)
    win.btnList:SetEnabled(not scan and open and #AHScanDB.lista > 0)
    win.btnStop:SetEnabled(scan ~= nil)
    win.btnSave:SetEnabled(scan == nil) -- no recargar a mitad de escaneo
    win.auto:SetChecked(AHScanDB.autoScan ~= false)
    win.btnSave:SetText(unsaved > 0
        and ("|cff00ff00Guardar (/reload)|r — %d sin guardar"):format(unsaved)
        or "Guardar en disco (/reload)")
end

local function ShowWindow()
    CreateWindow()
    if not win:IsShown() then
        PlaceWindow()
        win:Show()
    end
end

local function ToggleWindow()
    CreateWindow()
    if win:IsShown() then
        win:Hide()
    else
        AHScanDB.autoOpen = true
        ShowWindow()
    end
end

AHScan_ToggleWindow = ToggleWindow   -- para el botón del minimapa (AHScan_UI.lua)

-- Botón en la ventana de subastas: abre/cierra la ventana de AHScan.
local function CreateScanButton()
    if button or not AuctionHouseFrame then return end
    button = CreateFrame("Button", "AHScanButton", AuctionHouseFrame, "UIPanelButtonTemplate")
    button:SetSize(100, 22)
    -- Debajo de la ventana, a la derecha, en la fila de las pestañas (Buy/Sell/...):
    -- ahí no tapa Pujar/Comprar ni los botones de Auctionator.
    button:SetPoint("TOPRIGHT", AuctionHouseFrame, "BOTTOMRIGHT", -6, -2)
    button:SetFrameStrata("HIGH")
    button:SetText("AHScan")
    button:SetScript("OnClick", ToggleWindow)
end

-- Precio en el tooltip ------------------------------------------------------
-- Usa lo más reciente entre tu último escaneo (AHScanDB.precios) y la foto de la API que la app del PC
-- escribe en AHScan_API.lua (AHScanAPI; se carga al entrar al juego o con /reload).

-- Iconos de moneda del propio juego (este cliente no trae GetCoinTextureString).
local GOLD   = "|TInterface\\MoneyFrame\\UI-GoldIcon:12:12:2:0|t"
local SILVER = "|TInterface\\MoneyFrame\\UI-SilverIcon:12:12:2:0|t"
local COPPER = "|TInterface\\MoneyFrame\\UI-CopperIcon:12:12:2:0|t"

local function Money(c)
    if not c then return "-" end
    c = floor(c + 0.5)
    local g, s, k = floor(c / 10000), floor(c / 100) % 100, c % 100
    local parts = {}
    if g > 0 then parts[#parts + 1] = (BreakUpLargeNumbers and BreakUpLargeNumbers(g) or g) .. GOLD end
    if s > 0 or (g > 0 and k > 0) then parts[#parts + 1] = s .. SILVER end
    if k > 0 or #parts == 0 then parts[#parts + 1] = k .. COPPER end
    return table.concat(parts, " ")
end

local function Age(t)
    local s = time() - t
    if s < 3600 then return ("hace %d min"):format(math.max(1, floor(s / 60))) end
    if s < 172800 then return ("hace %d h"):format(floor(s / 3600)) end
    return ("hace %d días"):format(floor(s / 86400))
end

local function LastPrice(id)
    local own = AHScanDB and AHScanDB.precios and AHScanDB.precios[id]
    local api = AHScanAPI and AHScanAPI.p and AHScanAPI.p[id]
    local apiT = api and (api[4] or AHScanAPI.t) or 0
    if own and (not api or own[4] >= apiT) then
        return own[1], own[2], own[3], own[4], "tu escaneo"
    elseif api then
        return api[1], api[2], api[3], apiT, "API"
    end
end

AHScan_LastPrice = LastPrice   -- para el contador de farmeo (AHScan_UI.lua)

-- Cuántas hay en el hueco de bolsa/banco que tiene el ratón encima (para el precio del montón).
local function StackCount(tt)
    local ok, n = pcall(function()
        local owner = tt.GetOwner and tt:GetOwner()
        if not owner or not owner.GetID or not owner.GetParent then return nil end
        local parent = owner:GetParent()
        local bag, slot = parent and parent.GetID and parent:GetID(), owner:GetID()
        if not bag or not slot or slot == 0 then return nil end
        if C_Container and C_Container.GetContainerItemInfo then
            local info = C_Container.GetContainerItemInfo(bag, slot)
            return info and info.stackCount
        elseif GetContainerItemInfo then
            return select(2, GetContainerItemInfo(bag, slot))
        end
    end)
    return ok and n or nil
end

local function Num(n)
    return BreakUpLargeNumbers and BreakUpLargeNumbers(n or 0) or tostring(n or 0)
end

local LABEL = { 0.55, 0.78, 1 }   -- azul claro para las etiquetas, valores en blanco

local function AddPriceLines(tt, id, count, sinShow)
    if not id or not AHScanDB or AHScanDB.tooltip == false then return end
    -- En combate no se toca el tooltip: puede estar mostrando un botón protegido (barras de acción)
    -- y tocarlo desde un addon acaba en "AHScan has been blocked from an action".
    if InCombatLockdown and InCombatLockdown() then return end
    local mn, md, q, t, src = LastPrice(id)
    if not mn then return end
    local age = time() - t
    local ageColor = age < 2 * 3600 and "|cff66dd66" or age < 12 * 3600 and "|cffffcc33" or "|cffff6655"
    tt:AddLine(" ")
    tt:AddDoubleLine("|cff33ff99AHScan|r", ageColor .. Age(t) .. "|r |cff888888· " .. src .. "|r")
    tt:AddDoubleLine("   Mínimo", Money(mn), LABEL[1], LABEL[2], LABEL[3], 1, 1, 1)
    count = count or StackCount(tt)
    if count and count > 1 then
        tt:AddDoubleLine(("   Tus %d (al mínimo)"):format(count), Money(mn * count),
            LABEL[1], LABEL[2], LABEL[3], 1, 0.82, 0)
    end
    tt:AddDoubleLine("   En venta", Num(q), LABEL[1], LABEL[2], LABEL[3], 0.8, 0.8, 0.8)
    if not sinShow then tt:Show() end   -- con TooltipDataProcessor el juego ya lo recoloca
    if AHScanUI_TooltipChart then AHScanUI_TooltipChart(tt, id) end   -- gráfico de 7 días (AHScan_UI.lua)
end

local function TooltipItemId(tt, data)
    if data and data.id then return data.id end
    local _, link = tt:GetItem()
    return link and tonumber(link:match("item:(%d+)"))
end

local function HookTooltips()
    if TooltipDataProcessor and TooltipDataProcessor.AddTooltipPostCall and Enum.TooltipDataType then
        TooltipDataProcessor.AddTooltipPostCall(Enum.TooltipDataType.Item, function(tt, data)
            if tt and tt.AddLine then AddPriceLines(tt, TooltipItemId(tt, data), nil, true) end
        end)
    else
        for _, tt in ipairs({ GameTooltip, ItemRefTooltip }) do
            tt:HookScript("OnTooltipSetItem", function(self) AddPriceLines(self, TooltipItemId(self)) end)
        end
    end
end

-- Inventario (bolsas y banco) ------------------------------------------------
-- Se guarda en AHScanDB.inventario["Reino-Personaje"]; la app del PC lo exporta a trader/inventario.json.
-- El banco solo se puede leer con la ventana del banco abierta: se guarda la última vez que lo abriste.

local bankOpen = false

-- Los valores "secretos" del cliente (en mazmorras/combate) no se pueden leer ni guardar.
local function Secreto(v)
    return issecretvalue ~= nil and issecretvalue(v)
end

-- Texto del tooltip de una pieza (estadísticas, equipar, conjunto). nil si el juego aún no la ha cargado.
local function TooltipLineas(link, bag, slot)
    local T = C_TooltipInfo
    if not T then return nil end
    local data
    if bag == "puesto" then
        data = T.GetInventoryItem and T.GetInventoryItem("player", slot)
    elseif bag then
        data = T.GetBagItem and T.GetBagItem(bag, slot)
    end
    if not (data and data.lines and #data.lines > 1) then
        data = T.GetHyperlink and T.GetHyperlink(link)
    end
    if not (data and data.lines) or #data.lines < 2 then return nil end
    local out = {}
    for _, l in ipairs(data.lines) do
        local a, b = l.leftText, l.rightText
        if Secreto(a) or Secreto(b) then return nil end
        if a and a ~= "" then
            out[#out + 1] = (b and b ~= "") and (a .. " || " .. b) or a
        end
    end
    return #out > 1 and out or nil
end

-- Ficha de cada pieza equipable (puesta, en bolsas o en el banco); el tooltip se lee una vez por enlace y sesión.
local fichasSesion = {}
local function Ficha(inv, link, donde, bag, slot)
    if not link or Secreto(link) then return end
    local instant = (C_Item and C_Item.GetItemInfoInstant) or GetItemInfoInstant
    local id, _, _, loc, _, clase = instant(link)
    if not id or (clase ~= 2 and clase ~= 4) or not loc or loc == "" then return end
    inv.fichas = inv.fichas or {}
    local f = fichasSesion[link]
    if not f then
        local info = (C_Item and C_Item.GetItemInfo) or GetItemInfo
        local n, _, q, il = info(link)
        if not n then return end
        local ok, lineas = pcall(TooltipLineas, link, bag, slot)
        if not ok or not lineas then return end
        f = { id = id, n = n, q = q, il = il, loc = loc, lineas = lineas }
        local stats = (C_Item and C_Item.GetItemStats) or GetItemStats
        if stats then
            local ok2, st = pcall(stats, link)
            if ok2 and type(st) == "table" then
                f.stats = {}
                for k, v in pairs(st) do
                    if not Secreto(v) then f.stats[k] = v end
                end
            end
        end
        fichasSesion[link] = f
    end
    inv.fichas[link] = { id = f.id, n = f.n, q = f.q, il = f.il, loc = f.loc, lineas = f.lineas, stats = f.stats,
                         donde = donde }
end

-- Hoja de personaje: solo se guardan los números que el juego deja leer.
local function HojaPersonaje()
    local h = {}
    local function poner(clave, fn, ...)
        if not fn then return end
        local r = { pcall(fn, ...) }
        if not r[1] then return end
        local out = {}
        for i = 2, #r do
            local v = r[i]
            if not Secreto(v) and (type(v) == "number" or type(v) == "string") then out[#out + 1] = v end
        end
        if #out > 0 then h[clave] = out end
    end
    for i, n in ipairs({ "fuerza", "agilidad", "aguante", "intelecto", "espiritu" }) do
        poner(n, UnitStat, "player", i)
    end
    poner("raza", UnitRace, "player")
    poner("clase", UnitClass, "player")
    poner("poder_distancia", UnitRangedAttackPower, "player")
    poner("poder_cuerpo", UnitAttackPower, "player")
    poner("critico_distancia", GetRangedCritChance)
    poner("critico_cuerpo", GetCritChance)
    poner("golpe", GetHitModifier)
    poner("danio_distancia", UnitRangedDamage, "player")
    poner("vida", UnitHealthMax, "player")
    poner("armadura", UnitArmor, "player")
    if GetNumSkillLines and GetSkillLineInfo then
        for i = 1, GetNumSkillLines() or 0 do
            local n, cab, _, rango, _, bono, max = GetSkillLineInfo(i)
            if n and not cab and not Secreto(n) and not Secreto(rango) then
                h.habilidades = h.habilidades or {}
                h.habilidades[n] = { rango, bono, max }
            end
        end
    end
    return h
end

local function ReadBag(bag, out, inv, donde)
    local slots = (C_Container and C_Container.GetContainerNumSlots or GetContainerNumSlots)(bag) or 0
    for slot = 1, slots do
        local id, count
        if C_Container and C_Container.GetContainerItemInfo then
            local info = C_Container.GetContainerItemInfo(bag, slot)
            if info then id, count = info.itemID, info.stackCount end
        else
            local _, c, _, _, _, _, link, _, _, iid = GetContainerItemInfo(bag, slot)
            id, count = iid or (link and tonumber(link:match("item:(%d+)"))), c
        end
        if id then
            out[id] = (out[id] or 0) + ((count and count > 0) and count or 1)
            local gl = (C_Container and C_Container.GetContainerItemLink) or GetContainerItemLink
            if inv and gl then pcall(Ficha, inv, gl(bag, slot), donde, bag, slot) end
        end
    end
end

-- Clave de cada personaje. Dos personajes pueden llamarse igual (cambia el apellido, que no siempre se puede
-- leer), así que se añade el id único del GUID: "Servidor 1234-Nombre#0123ABCD".
local miClave
local function ClaveInventario()
    if miClave then return miClave end
    local guid = UnitGUID("player")
    if not guid or Secreto(guid) then return nil end
    local nombre = UnitName("player")
    if not nombre or Secreto(nombre) then return nil end
    miClave = AHScan_Realm() .. "-" .. nombre .. "#" .. (guid:match("([^%-]+)$") or guid)
    return miClave
end

local function SaveInventory()
    if not AHScanDB then return end
    local nb = (NUM_BAG_SLOTS or 4) + (NUM_REAGENTBAG_SLOTS or 0)   -- bolsas que llevas encima
    local bags = {}
    for bag = 0, nb do ReadBag(bag, bags) end
    local money = GetMoney() or 0
    -- Al cerrar sesión (o antes de cargar del todo) el juego devuelve bolsas vacías y 0 de oro:
    -- no se guarda nada para no machacar el último inventario bueno.
    if money == 0 and next(bags) == nil then return end
    local key = ClaveInventario()
    if not key then return end
    local inv = AHScanDB.inventario[key] or {}
    AHScanDB.inventario[key] = inv
    inv.t, inv.oro, inv.bolsas = time(), money, bags
    -- Fichas: se rehacen las de bolsas y lo puesto; las del banco solo con el banco abierto.
    for link, f in pairs(inv.fichas or {}) do
        if f.donde ~= "banco" or bankOpen then inv.fichas[link] = nil end
    end
    for bag = 0, nb do ReadBag(bag, {}, inv, "bolsas") end
    local okHoja, hoja = pcall(HojaPersonaje)
    if okHoja and hoja and next(hoja) then inv.hoja = hoja end
    inv.nivel, inv.guid, inv.srv = UnitLevel("player"), UnitGUID("player") or inv.guid, AHScan_ServerId() or inv.srv
    if bankOpen then
        local bank = {}
        ReadBag(BANK_CONTAINER or -1, bank, inv, "banco")
        for bag = nb + 1, nb + (NUM_BANKBAGSLOTS or 6) do ReadBag(bag, bank, inv, "banco") end
        inv.banco, inv.banco_t = bank, time()
    end
    -- Equipo puesto: ranuras 1-19 (cabeza ... tabardo). ench = id del encantamiento del enlace.
    local gear = {}
    for slot = 1, 19 do
        local link = GetInventoryItemLink("player", slot)
        if link then
            local id, ench = link:match("item:(%d+):(%d*)")
            id = tonumber(id)
            if id then
                pcall(Ficha, inv, link, "puesto", "puesto", slot)
                local info = (C_Item and C_Item.GetItemInfo) or GetItemInfo
                local name, _, quality, ilvl
                if info then name, _, quality, ilvl = info(link) end
                gear[slot] = { id = id, n = name or link:match("%[(.-)%]"), q = quality, il = ilvl,
                               ench = tonumber(ench) }
            end
        end
    end
    if next(gear) then inv.equipo = gear end
    local names = {}
    for _, tbl in ipairs({ inv.bolsas or {}, inv.banco or {} }) do
        for id in pairs(tbl) do names[id] = ItemName(id) end
    end
    inv.nombres = names
end

local invPending = false
local function SaveInventorySoon()
    if invPending then return end
    invPending = true
    C_Timer.After(2, function() invPending = false; SaveInventory() end)
end

-- Eventos -------------------------------------------------------------------

driver:RegisterEvent("ADDON_LOADED")
driver:RegisterEvent("PLAYER_ENTERING_WORLD")
driver:RegisterEvent("PLAYER_LOGOUT")
driver:RegisterEvent("BAG_UPDATE")
driver:RegisterEvent("PLAYER_MONEY")
driver:RegisterEvent("PLAYER_EQUIPMENT_CHANGED")
driver:RegisterEvent("BANKFRAME_OPENED")
driver:RegisterEvent("BANKFRAME_CLOSED")
driver:RegisterEvent("PLAYERBANKSLOTS_CHANGED")
driver:RegisterEvent("AUCTION_HOUSE_SHOW")
driver:RegisterEvent("AUCTION_HOUSE_CLOSED")
driver:RegisterEvent("REPLICATE_ITEM_LIST_UPDATE")
driver:RegisterEvent("COMMODITY_SEARCH_RESULTS_UPDATED")
driver:RegisterEvent("ITEM_SEARCH_RESULTS_UPDATED")
driver:SetScript("OnEvent", function(_, event, arg1)
    if event == "ADDON_LOADED" and arg1 == ADDON_NAME then
        AHScanDB = AHScanDB or {}
        AHScanDB.scans = AHScanDB.scans or {}
        AHScanDB.lista = AHScanDB.lista or {}
        AHScanDB.precios = AHScanDB.precios or {}
        AHScanDB.inventario = AHScanDB.inventario or {}
        for i, v in ipairs(AHScanDB.lista) do
            if type(v) == "string" then AHScanDB.lista[i] = { name = v } end
        end
        HookTooltips()
    elseif event == "PLAYER_ENTERING_WORLD" or event == "BAG_UPDATE" or event == "PLAYER_MONEY"
        or event == "PLAYERBANKSLOTS_CHANGED" or event == "PLAYER_EQUIPMENT_CHANGED" then
        SaveInventorySoon()
    elseif event == "BANKFRAME_OPENED" then
        bankOpen = true
        SaveInventorySoon()
    elseif event == "BANKFRAME_CLOSED" then
        bankOpen = false   -- al cerrar ya no se puede leer: se queda la última lectura con el banco abierto
    elseif event == "PLAYER_LOGOUT" then
        SaveInventory()
    elseif event == "AUCTION_HOUSE_SHOW" then
        CreateScanButton()
        if AHScanDB.autoOpen ~= false then ShowWindow() end
        -- Escaneo automático: solo al ABRIR la subasta (no se repite mientras sigue abierta).
        if AHScanDB.autoScan ~= false and FullScanWait() == 0 then
            C_Timer.After(2, function()
                if AHScanDB.autoScan ~= false and not scan and AuctionHouseOpen() and FullScanWait() == 0 then
                    Print("Escaneo automático al abrir la subasta.")
                    StartFull()
                end
            end)
        end
    elseif event == "AUCTION_HOUSE_CLOSED" then
        Cancel("se cerró la casa de subastas")
        if win and win:IsShown() then
            win.autoHiding = true
            win:Hide()
            win.autoHiding = false
        end
    elseif not scan then
        return
    elseif event == "REPLICATE_ITEM_LIST_UPDATE" then
        if scan.phase == "waitReplicate" then
            scan.total = C_AuctionHouse.GetNumReplicateItems() or 0
            scan.index = 0
            scan.missing = {}
            scan.retries = 0
            scan.phase = "readAll"
            Print(("Recibidas %d subastas. Procesando..."):format(scan.total))
        end
    elseif scan.mode == "lista" and scan.phase == "waitSearch" then
        local q = CurrentItem()
        if event == "COMMODITY_SEARCH_RESULTS_UPDATED" and arg1 == q.id then
            OnSearchResults("commodity",
                C_AuctionHouse.HasSearchResults(C_AuctionHouse.MakeItemKey(q.id)),
                C_AuctionHouse.HasFullCommoditySearchResults(q.id))
        elseif event == "ITEM_SEARCH_RESULTS_UPDATED" and type(arg1) == "table" and arg1.itemID == q.id then
            scan.itemKey = arg1
            OnSearchResults("item",
                C_AuctionHouse.HasSearchResults(arg1),
                C_AuctionHouse.HasFullItemSearchResults(arg1))
        end
    end
end)

-- Comandos ------------------------------------------------------------------

-- Acepta un enlace (shift+clic), un ID numérico o un nombre de ítem ya visto.
local function ParseItem(text)
    text = strtrim(text or "")
    if text == "" then return nil end
    local id = tonumber(text:match("item:(%d+)") or text:match("^(%d+)$"))
    local name = text:match("%[(.-)%]")
    if not id then
        id = C_Item.GetItemInfoInstant(text)
        name = name or text
    end
    if id then name = ItemName(id, name) end
    return id, name
end

local function ListCommand(rest)
    local sub, arg = rest:match("^(%S*)%s*(.-)$")
    sub = strlower(sub or "")
    local lista = AHScanDB.lista

    if sub == "" then
        StartList()
    elseif sub == "add" then
        local id, name = ParseItem(arg)
        if not id then
            Print("No reconozco ese ítem. Escribe /ahscan lista add y haz shift+clic en el enlace del ítem.")
            return
        end
        for _, it in ipairs(lista) do
            if it.id == id then Print(name .. " ya está en la lista."); return end
        end
        lista[#lista + 1] = { id = id, name = name }
        Print(("Añadido: %s (%d en la lista)"):format(name, #lista))
    elseif sub == "quitar" then
        local id, name = ParseItem(arg)
        local lname = strlower(name or arg or "")
        for i, it in ipairs(lista) do
            if (id and it.id == id) or strlower(it.name or "") == lname then
                table.remove(lista, i)
                Print("Quitado: " .. (it.name or tostring(it.id)))
                return
            end
        end
        Print("No está en la lista: " .. arg)
    elseif sub == "ver" then
        if #lista == 0 then Print("La lista está vacía."); return end
        Print(("Tu lista (%d):"):format(#lista))
        for i, it in ipairs(lista) do
            print(("  %d. %s (%s)"):format(i, it.name or "?", it.id and tostring(it.id) or "sin ID"))
        end
    else
        Print("Uso: /ahscan lista [add|quitar|ver] <ítem>")
    end
end

SLASH_AHSCAN1 = "/ahscan"
SlashCmdList["AHSCAN"] = function(msg)
    local cmd, rest = (msg or ""):match("^(%S*)%s*(.-)$")
    cmd = strlower(cmd or "")

    if cmd == "" or cmd == "ventana" then
        ToggleWindow()
    elseif cmd == "completo" then
        StartFull()
    elseif cmd == "lista" then
        ListCommand(rest)
    elseif cmd == "parar" then
        if scan then Cancel() else Print("No hay ningún escaneo en curso.") end
    elseif cmd == "estado" then
        local s = AHScanDB.scans
        Print(("%d escaneos guardados."):format(#s))
        if #s > 0 then
            local last = s[#s]
            Print(("Último: %s %s (%s, %s)"):format(last.fecha, last.hora, last.reino, last.tipo))
        end
    elseif cmd == "panel" then
        if AHScanUI_Toggle then AHScanUI_Toggle(rest ~= "" and rest or nil) end
    elseif cmd == "grafica" or cmd == "gráfica" then
        AHScanDB.tooltipGrafica = AHScanDB.tooltipGrafica == false
        Print(AHScanDB.tooltipGrafica and "Gráfico en el tooltip activado." or "Gráfico en el tooltip desactivado.")
    elseif cmd == "minimapa" then
        if AHScanUI_MinimapToggle then AHScanUI_MinimapToggle() end
    elseif cmd == "tooltip" then
        AHScanDB.tooltip = AHScanDB.tooltip == false
        Print(AHScanDB.tooltip and "Precio en el tooltip activado." or "Precio en el tooltip desactivado.")
    elseif cmd == "inventario" then
        SaveInventory()
        local inv = AHScanDB.inventario[ClaveInventario() or ""] or {}
        local nb, nk = 0, 0
        for _ in pairs(inv.bolsas or {}) do nb = nb + 1 end
        for _ in pairs(inv.banco or {}) do nk = nk + 1 end
        Print(("Inventario guardado: %d ítems en bolsas, %d en el banco%s. Pulsa Guardar (/reload) y exporta en la app.")
            :format(nb, nk, inv.banco_t and (" (banco leído " .. date("%d/%m %H:%M", inv.banco_t) .. ")")
                or " (abre el banco una vez para leerlo)"))
    elseif cmd == "limpiar" then
        local n = #AHScanDB.scans
        wipe(AHScanDB.scans)
        Print(("Borrados %d escaneos. Recuerda exportarlos antes con el script de Python."):format(n))
    else
        Print("Comandos: /aht (panel: cartera, chollos, buscar, mercado), /ahscan (ventana), /ahscan completo, /ahscan lista [add|quitar|ver], /ahscan estado, "
            .. "/ahscan inventario, /ahscan tooltip, /ahscan grafica, /ahscan minimapa, /ahscan limpiar, /ahscan parar")
    end
end
