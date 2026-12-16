-- MonfiAnime: recuerda el tamaño y la altura de los subtítulos entre sesiones.
-- Se guarda en portable_config/monfi-subs.json cada vez que los cambias (Alt+↑/↓, Ctrl+↑/↓).
local utils = require "mp.utils"
local PATH = mp.command_native({ "expand-path", "~~/monfi-subs.json" })
local KEYS = { "sub-scale", "sub-pos" }
local loaded, timer = false, nil

local function load()
    local f = io.open(PATH, "r")
    if f then
        local data = utils.parse_json(f:read("*a") or "")
        f:close()
        if type(data) == "table" then
            for _, k in ipairs(KEYS) do
                if data[k] ~= nil then mp.set_property_native(k, data[k]) end
            end
        end
    end
    loaded = true
end

local function save()
    local data = {}
    for _, k in ipairs(KEYS) do data[k] = mp.get_property_native(k) end
    local f = io.open(PATH, "w")
    if f then f:write(utils.format_json(data)); f:close() end
end

load()
for _, k in ipairs(KEYS) do
    mp.observe_property(k, "native", function()
        if not loaded then return end
        if timer then timer:kill() end
        timer = mp.add_timeout(1, save)
    end)
end
