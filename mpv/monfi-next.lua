-- MonfiAnime: siguiente episodio. El servidor avisa cuando está preparado (script-message
-- monfi-next <ep> <auto>) y aquí se enseña una tarjeta discreta: al empezar el ending (si se
-- detecta por los capítulos) y, con cuenta atrás, en los últimos segundos. Para
-- pedirlo se pone user-data/monfi/next = "go"; el servidor lo ve y cambia de vídeo.
local mp = require("mp")
local assdraw = require("mp.assdraw")

local SHOW = 12 -- segundos antes del final
local ED_SHOW = 14 -- segundos que se queda al empezar el ending
local W, H = 286, 78 -- tamaño de la tarjeta con la ventana a 720 de alto

local ep, auto, asked, dismissed = nil, true, false, false
local ed_start, mode = nil, nil -- mode: "ed" (al empezar el ending) | "end" (cuenta atrás)
local visible, alpha, hover, box = false, 0, false, nil
local overlay = mp.create_osd_overlay("ass-events")
local timer

local function set_state(v)
    mp.set_property("user-data/monfi/next", v)
end

local function hex(a) -- transparencia ASS a partir de una opacidad 0..1
    return string.format("%02X", math.floor(255 * (1 - a) + 0.5))
end

local hide

-- ¿Dónde empieza el ending? Por el nombre del capítulo o, si no tienen nombres útiles, por uno
-- de ~90 s en el último tramo. Sin capítulos no se sabe: nil.
local function find_ending()
    local dur = mp.get_property_number("duration", 0) or 0
    local list = mp.get_property_native("chapter-list") or {}
    if dur < 300 or #list < 2 then return nil end
    for _, c in ipairs(list) do
        local t = " " .. (c.title or ""):lower() .. " "
        if c.time > dur * 0.5 and (t:find("ending") or t:find("credits") or t:find("outro")
            or t:find("[^%a]ed%d?[^%a]")) then
            return c.time
        end
    end
    for i, c in ipairs(list) do
        local len = (list[i + 1] and list[i + 1].time or dur) - c.time
        if c.time > dur * 0.7 and len >= 80 and len <= 100 then return c.time end
    end
    return nil
end

local function go()
    if not ep or asked then return end
    asked = true
    hide()
    mp.osd_message("Episodio " .. ep .. "…", 4)
    set_state("go")
end

local function draw(left)
    local ow, oh = mp.get_osd_size()
    if not ow or ow == 0 then return end
    local k = oh / 720
    local w, h, m = W * k, H * k, 28 * k
    local x, y = ow - w - m, oh - h - 104 * k + (1 - alpha) * 10 * k
    box = { x, y, x + w, y + h }
    local a = assdraw.ass_new()
    local function shape(color, op, x0, y0, x1, y1, r)
        a:new_event()
        a:append(string.format("{\\an7\\pos(0,0)\\bord0\\shad0\\blur%.1f\\1c&H%s&\\1a&H%s&}",
            0.4, color, hex(op * alpha)))
        a:draw_start()
        a:round_rect_cw(x0, y0, x1, y1, r)
        a:draw_stop()
    end
    local function text(size, color, op, tx, ty, an, s, bold)
        a:new_event()
        a:append(string.format(
            "{\\an%d\\pos(%.1f,%.1f)\\bord0\\shad0\\fnSegoe UI%s\\fs%.1f\\1c&H%s&\\1a&H%s&}%s",
            an, tx, ty, bold and " Semibold" or "", size * k, color, hex(op * alpha), s))
    end
    shape("231218", hover and 0.96 or 0.88, x, y, x + w, y + h, 12 * k)
    text(14, "B89AA5", 1, x + 18 * k, y + 12 * k, 7, "A continuación")
    text(25, "FAF1F5", 1, x + 18 * k, y + 30 * k, 7, "Episodio " .. ep, true)
    -- En el ending, Enter es del botón "Skip ED": aquí se usa Mayús+N.
    local key = mode == "ed" and "Mayús+N · ver ya" or "Enter · ver ya"
    text(13, hover and "FAF1F5" or "FAC6D6", 1, x + w - 18 * k, y + 14 * k, 9, key)
    if mode == "end" then
        text(13, "B89AA5", 1, x + w - 18 * k, y + 36 * k, 9, "Esc · quitar")
    end
    if mode == "end" then -- la barra es la cuenta atrás: en el ending no pasa solo
        local bx, bw, by = x + 18 * k, w - 36 * k, y + h - 11 * k
        shape("5A3743", 0.9, bx, by, bx + bw, by + 3 * k, 1.5 * k)
        local done = math.max(0, math.min(1, 1 - left / SHOW))
        if done > 0.02 then
            shape("E8729B", 1, bx, by, bx + bw * done, by + 3 * k, 1.5 * k)
        end
    end
    overlay.res_x, overlay.res_y = ow, oh
    overlay.z = 50
    overlay.data = a.text
    overlay:update()
end

local function dismiss()
    dismissed = true
    hide()
    mp.set_property("keep-open", "no") -- al acabar, MPV se cierra como siempre
end

local function on_mouse(_, p)
    local inside = visible and p and box and p.hover
        and p.x >= box[1] and p.x <= box[3] and p.y >= box[2] and p.y <= box[4] or false
    if inside == hover then return end
    hover = inside
    if hover then
        mp.add_forced_key_binding("MBTN_LEFT", "monfi-next-click", go)
    else
        mp.remove_key_binding("monfi-next-click")
    end
end

hide = function()
    if timer then timer:kill() timer = nil end
    if visible then
        mp.remove_key_binding("monfi-next-enter")
        mp.remove_key_binding("monfi-next-esc")
    end
    mp.remove_key_binding("monfi-next-click")
    visible, hover, alpha, box, mode = false, false, 0, nil, nil
    overlay:remove()
end

local function show(m)
    if visible and mode == m then return end
    if visible then hide() end
    visible, mode = true, m
    if m == "end" then
        mp.add_forced_key_binding("ENTER", "monfi-next-enter", go)
        mp.add_forced_key_binding("ESC", "monfi-next-esc", dismiss)
    end
    timer = mp.add_periodic_timer(0.05, function()
        alpha = math.min(1, alpha + 0.12)
        draw(mp.get_property_number("time-remaining", 0) or 0)
    end)
end

mp.observe_property("time-remaining", "number", function(_, left)
    if not ep or not auto or asked or dismissed or not left then return end
    local dur = mp.get_property_number("duration", 0) or 0
    local pos = dur - left
    if dur > 60 and left <= SHOW then
        show("end")
    elseif ed_start and pos >= ed_start and pos < ed_start + ED_SHOW then
        show("ed")
    elseif visible and (mode == "ed" or left > SHOW + 1) then
        hide()
    end
end)

mp.observe_property("eof-reached", "bool", function(_, eof)
    if eof and ep and auto and not dismissed then go() end
end)

mp.observe_property("mouse-pos", "native", on_mouse)

mp.register_script_message("monfi-next", function(n, a)
    ep, auto, asked, dismissed = tonumber(n), a == "yes", false, false
    ed_start = find_ending()
    -- La ventana espera en el último fotograma en vez de cerrarse mientras cambia.
    if auto then mp.set_property("keep-open", "yes") end
end)

mp.register_event("start-file", function()
    hide()
    ep, asked, dismissed, ed_start = nil, false, false, nil
    mp.set_property("keep-open", "no")
    set_state("")
end)

mp.add_key_binding("N", "monfi-next-now", function()
    if ep then go() else mp.osd_message("El siguiente episodio aún no está preparado", 3) end
end)
