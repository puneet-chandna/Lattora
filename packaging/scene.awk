# The first scene of an installation: every megabyte is a block that falls into a hall of servers.
# It draws exactly what Hall in scripts/lattora_scene.py draws, so the program can go on with the same picture.
# A line of input is one frame: seconds, a finer clock or 0, bytes, phase, share of the phase,
# LINESxCOLUMNS of the window or 0x0, and 1 after Ctrl+Z. One line goes back when it is drawn.
function letter(name, place) { place = int(place*(shades[name]-1)+.5); if (place < 0) place = 0; if (place >= shades[name]) place = shades[name]-1; return substr(letters, first[name]+place+1, 1) }
function up(value) { return value == int(value) ? value : value > 0 ? int(value)+1 : int(value) }
function round(value) { return value < 0 ? -int(.5-value) : int(value+.5) }
function ramp(name, count, stops,   n, stop, part, one, two, i, at, k, c, v) {
  n = split(stops, stop, " "); shades[name] = count; first[name] = made
  for (i = 0; i < count; i++) {
    at = i/(count-1)
    for (k = 1; k < n-1; k++) { split(stop[k+1], two, ","); if (at <= two[1]) break }
    split(stop[k], one, ","); split(stop[k+1], two, ","); part = (at-one[1])/(two[1]-one[1]); if (part < 0) part = 0
    c = substr(letters, ++made, 1)
    for (v = 1; v <= 3; v++) rgb[c, v] = int(one[v+1]+(two[v+1]-one[v+1])*part+.5)
    pen[c] = c; while (length(pen[c]) < 256) pen[c] = pen[c] pen[c]
  }
}
# The rows of one face, from its corners "x,y,z x,y,z ...".
function face(name, corners,   n, corner, p, i, j, x, y, low, high, r, a, b, c, m) {
  n = split(corners, corner, " "); low = 1e9; high = -1e9
  for (i = 1; i <= n; i++) { split(corner[i], p, ","); x[i] = right*(p[1]-p[2]); y[i] = -(rise*(p[1]+p[2])+tall*p[3]); if (y[i] < low) low = y[i]; if (y[i] > high) high = y[i] }
  rows[name] = 0
  for (r = up(low-.5); r < up(high-.5); r++) {
    m = r+.5; a = 1e9; b = -1e9
    for (i = 1; i <= n; i++) { j = i%n+1; if ((y[i] <= m) != (y[j] <= m)) { c = x[i]+(x[j]-x[i])*(m-y[i])/(y[j]-y[i]); if (c < a) a = c; if (c > b) b = c } }
    a = up(a-.5); b = up(b-.5); if (b > a) { i = ++rows[name]; row[name, i] = r; from[name, i] = a; to[name, i] = b }
  }
}
function box(name, a, b, c, d, e, f) {     # From a, b, c to d, e, f.
  face(name "top", a "," b "," f " " d "," b "," f " " d "," e "," f " " a "," e "," f)
  face(name "side", a "," b "," c " " a "," e "," c " " a "," e "," f " " a "," b "," f)
  face(name "front", a "," b "," c " " d "," b "," c " " d "," b "," f " " a "," b "," f)
}
function fill(name, x, y, c,   i, r, a, b) {
  for (i = 1; i <= rows[name]; i++) {
    r = y+row[name, i]; if (r < 0 || r >= high) continue
    a = x+from[name, i]; b = x+to[name, i]; if (a < 0) a = 0; if (b > wide) b = wide
    if (b > a) line[r] = substr(line[r], 1, a) substr(pen[c], 1, b-a) substr(line[r], b+1)
  }
}
function cube(n, lift, tone,   x, y, z, k) {
  k = n%room; z = int(k/4)+lift; x = X[int(n/room)]+k%2; y = Y[int(n/room)]+int(k%4/2)
  k = -(rise*(x+y)+tall*z); x = middle+round(right*(x-y)); y = ground+round(k)
  fill("cube" "top", x, y, letter("block", tone+.27)); fill("cube" "side", x, y, letter("block", tone-.17)); fill("cube" "front", x, y, letter("block", tone))
}
# A layer is filled from the front corner, so all of it that is in front of a block is painted again.
function layer(n, last, lift, now,   k) { cube(n, lift, warmth(n, now)); for (k = n-1; k >= n-n%4; k--) if (k < last) cube(k, 0, warmth(k, now)) }
function warmth(n, now,   left) { left = 1-(now-at[n]-.42)/.5; if (left < 0) left = 0; if (left > 1) left = 1; return tone(n)+.06*int(5*left+.5) }
function tone(n,   t, k, ready) {
  k = n%4; t = .24+((k%2+int(k/2)+int(n/4))%2 ? .045 : 0); ready = opened*(blocks+8)-n
  if (ready > 0) t += .07*(ready < 4 ? ready/4 : 1)
  if (opened > 0 && opened < 1 && ready > -1 && ready < 9) t += .12*(1-(ready > 4 ? ready-4 : 4-ready)/5)
  return t
}
function lose(n, now,   gone, k, x, y, i, light, names) {
  gone = (now-lost-.35*n/blocks)/.5; if (gone <= 0) { cube(n, 0, tone(n)); return }; if (gone >= 1) return
  k = n%room; x = X[int(n/room)]+k%2; y = Y[int(n/room)]+int(k%4/2); k = -(rise*(x+y)+tall*int(k/4)); x = middle+round(right*(x-y)); y = ground+round(k)
  split("top side front", names, " "); split("1.27 .83 1", light, " ")
  for (i = 1; i < 4; i++) fill("cube" names[i], x, y, gone < .85 ? letter("red", .62*light[i]*(1-gone)) : letter("floor", .2*light[i]))
}
function plate(s, now,   x, y, warm) {
  x = middle+round(right*(X[s]-Y[s])); y = ground+round(-rise*(X[s]+Y[s])); fill("plate" "top", x, y, letter("floor", .52))
  if (s*room < fallen) { fill("plate" "side", x, y, letter("floor", .55+.4*.62)); fill("plate" "front", x, y, letter("floor", .95)) }
  else if (lost) { warm = (now-lost-.05*s)/.3; if (warm < 0) warm = 0; if (warm > 1) warm = 1; fill("plate" "side", x, y, letter(warm < .97 ? "warm" : "floor", warm < .97 ? .66*.62*(1-warm) : .19)); fill("plate" "front", x, y, letter(warm < .97 ? "warm" : "floor", warm < .97 ? .66*(1-warm) : .3)) }
  else { warm = .66+.06*sin(now*2.1-I[s]*.7-J[s]*.9); fill("plate" "side", x, y, letter("warm", warm*.62)); fill("plate" "front", x, y, letter("warm", warm)) }
}
function code(r, g, b, back,   i, d, best, found, s, key, near, red) {
  key = r "," g "," b "," back; if (key in codes) return codes[key]
  if (depth == 24) s = 38+back ";2;" r ";" g ";" b
  else {
    red = r-g > 2*(g > b ? g-b : 0)         # Red says that something is wrong, so only a red gets it.
    best = 1e9; for (i = 1; i <= basics; i++) { split(basic[i], near, ","); if (!red && near[1] ~ /^(131|167|31)$/) continue; d = (r-near[2])^2+(g-near[3])^2+(b-near[4])^2; if (d < best) { best = d; found = near[1] } }
    s = depth == 8 ? 38+back ";5;" found : found+back
  }
  return codes[key] = s
}
# The sign and the colours that are nearest to the 16 samples of a cell.
function cell(key,   i, j, c, v, red, green, blue, holes, m, r, n, x, y, z, h, rx, ry, rz, worth, best, one, two, inked, clear) {
  c = substr(key, 1, 1); if (key == substr(pen[c], 1, 16)) return c == none ? " " : "|" code(rgb[c, 1], rgb[c, 2], rgb[c, 3], 10) "| "
  for (i = 0; i < 7; i++) red[i] = green[i] = blue[i] = holes[i] = 0
  for (i = 0; i < 16; i++) {     # Sums of the quarters 1 to 4, of the first row 5 and the last row 6, and of all 0.
    c = substr(key, i+1, 1); x = rgb[c, 1]; y = rgb[c, 2]; z = rgb[c, 3]; h = c == none; j = (i > 7)*2+(i%4 > 1)+1
    red[j] += x; green[j] += y; blue[j] += z; holes[j] += h
    if (i < 4 || i > 11) { j = i < 4 ? 5 : 6; red[j] += x; green[j] += y; blue[j] += z; holes[j] += h }
  }
  for (j = 1; j < 5; j++) { red[0] += red[j]; green[0] += green[j]; blue[0] += blue[j]; holes[0] += holes[j] }
  best = -1
  for (m = 1; m <= signs; m++) {
    i = one_[m]; j = two_[m]; n = count[m]
    if (j < 0) { x = red[0]-red[i]; y = green[0]-green[i]; z = blue[0]-blue[i]; h = holes[0]-holes[i] }
    else if (j) { x = red[i]+red[j]; y = green[i]+green[j]; z = blue[i]+blue[j]; h = holes[i]+holes[j] }
    else { x = red[i]; y = green[i]; z = blue[i]; h = holes[i] }
    if (h == n && other[m] == "") continue
    rx = red[0]-x; ry = green[0]-y; rz = blue[0]-z; worth = (x*x+y*y+z*z)/n+(rx*rx+ry*ry+rz*rz)/(16-n)
    if (worth > best+.000001) { best = worth; r = m }
  }
  m = r; i = one_[m]; j = two_[m]; n = count[m]
  if (j < 0) { x = red[0]-red[i]; y = green[0]-green[i]; z = blue[0]-blue[i]; h = holes[0]-holes[i] }
  else { x = red[i]+(j ? red[j] : 0); y = green[i]+(j ? green[j] : 0); z = blue[i]+(j ? blue[j] : 0); h = holes[i]+(j ? holes[j] : 0) }
  inked = h == n; clear = holes[0]-h == 16-n; v = 16-n
  two = clear ? "" : code(int((red[0]-x)/v+.5), int((green[0]-y)/v+.5), int((blue[0]-z)/v+.5), inked ? 0 : 10)
  return inked ? two "||" other[m] : code(int(x/n+.5), int(y/n+.5), int(z/n+.5), 0) "|" two "|" sign[m]
}
function picture(   x, a, b, c, d, key, out, at, fore, back, part, l) {
  out = ""
  for (l = 0; l < lines; l++) {
    a = line[4*l]; b = line[4*l+1]; c = line[4*l+2]; d = line[4*l+3]
    if (a != old[4*l] || b != old[4*l+1] || c != old[4*l+2] || d != old[4*l+3]) {
      at = -1; fore = back = ""
      for (x = 0; x < columns; x++) {
        if (x%6 == 0) {         # Six cells at once, because most of them did not change.
          while (x < columns && substr(a, 4*x+1, 24) == substr(old[4*l], 4*x+1, 24) && substr(b, 4*x+1, 24) == substr(old[4*l+1], 4*x+1, 24) && substr(c, 4*x+1, 24) == substr(old[4*l+2], 4*x+1, 24) && substr(d, 4*x+1, 24) == substr(old[4*l+3], 4*x+1, 24)) x += 6
          if (x >= columns) break
        }
        key = substr(a, 4*x+1, 4) substr(b, 4*x+1, 4) substr(c, 4*x+1, 4) substr(d, 4*x+1, 4)
        if (key == cells[l, x]) continue
        cells[l, x] = key; if (!(key in known)) known[key] = cell(key)
        if (at != x) out = out "\033[" x+1 "G"
        at = x+1
        if (known[key] == " ") { part[1] = part[2] = ""; part[3] = " " } else split(known[key], part, "|")
        if (part[1] != fore && part[3] != " ") { out = out "\033[" (part[1] == "" ? 39 : part[1]) "m"; fore = part[1] }
        if (part[2] != back) { out = out "\033[" (part[2] == "" ? 49 : part[2]) "m"; back = part[2] }
        out = out part[3]
      }
      if (fore back != "") out = out "\033[0m"
      old[4*l] = a; old[4*l+1] = b; old[4*l+2] = c; old[4*l+3] = d
    }
    out = out "\r\n"
  }
  return out
}
function caption(phase, share, now,   left, right_, n, mb, fast, rest, gap) {
  left = "   " phase; right_ = ""
  if (phase == "Downloading") {
    right_ = sprintf("%" length(total) "d of %d MB", int(bytes/1e6+.5), total)
    if (speed > 0 && now > 1) { fast = speed/1e6; rest = (size-bytes)/speed; if (rest < 1) rest = 1
      right_ = right_ "   " sprintf(fast >= 9.95 ? "%3.0f MB/s" : "%3.1f MB/s", fast) "   " sprintf("%6s left", rest < 99.5 ? sprintf("%.0f s", rest) : rest < 5970 ? sprintf("%.0f min", rest/60) : sprintf("%.0f h", rest/3600)) }
  } else if (phase == "Unpacking") right_ = sprintf("%3d %%", 100*share)
  n = columns-4 < 74 ? columns-4 : 74; gap = n-8-length(version)-length(left)-length(right_)
  while (gap < 2 && right_ != "") { if (!sub(/   [^ ]+ [^ ]+( left)?$/, "", right_)) right_ = ""; gap = n-8-length(version)-length(left)-length(right_) }
  mb = int((columns-n)/2); if (mb < 2) mb = 2
  return sprintf("%" mb "s", "") bold "Lattora " accent version plain left sprintf("%" gap "s", "") muted right_ plain "\033[K"
}
function room_for_it(   n) { printf "\r\n"; for (n = 0; n < lines+2; n++) printf "\r\n"; drawn = lines+2 }
function setup(   n, i, j) {
  wide = 4*columns; high = 4*lines
  for (right = columns; right > 3; right--) {
    rise = int(.155*right+.5); if (rise < 1) rise = 1; tall = int(.64*right+.5)
    if (reach*right <= (columns < 132 ? wide : 528)-8 && reach*rise+(storeys+.45)*tall <= high) break
  }
  middle = 2*columns; ground = high-round(reach/2*rise+.45*tall)-1
  servers = 0; for (n = 5; n >= 0; n--) for (i = 0; i < 4; i++) { j = n-i; if (j >= 0 && j < 3) { I[servers+0] = i; J[servers+0] = j; X[servers+0] = i*2.75-5.125; Y[servers+0] = j*2.75-3.75; servers++ } }
  box("cube", 0, 0, 0, 1, 1, 1); for (n = 1; n < 9; n++) box("part" n, 0, 0, 0, 1, 1, n/8); box("plate", -.2, -.2, -.45, 2.2, 2.2, 0)
  empty = ""; for (n = 0; n < wide; n += 256) empty = empty pen[none]
  empty = substr(empty, 1, wide); for (n = 0; n < high; n++) base[n] = old[n] = empty
  key = substr(empty, 1, 16); for (n = 0; n < lines; n++) for (x = 0; x < columns; x++) cells[n, x] = key
}
BEGIN {
  for (n = 33; n < 127; n++) if (n != 34 && n != 92) letters = letters sprintf("%c", n)
  if (light) { ramp("floor", 16, "0,246,243,236 .5,222,224,214 1,184,196,190"); ramp("block", 46, "0,16,74,68 .36,38,122,111 .72,84,184,164 1,190,236,224"); ramp("warm", 20, "0,246,243,236 .85,214,150,62 1,190,120,40") }
  else { ramp("floor", 16, "0,13,23,27 .5,19,43,52 1,43,82,92"); ramp("block", 46, "0,22,62,61 .36,47,143,131 .72,114,209,189 1,233,250,245"); ramp("warm", 20, "0,13,23,27 .85,242,193,121 1,255,226,176") }
  if (light) ramp("red", 9, "0,246,243,236 1,196,62,58"); else ramp("red", 9, "0,13,23,27 1,217,83,79")
  none = substr(letters, 1, 1)
  if (depth == 8) few = light ? "254,232,232,224 252,212,216,207 250,188,199,193 23,18,78,72 30,36,112,102 36,55,145,131 79,86,186,166 158,165,222,208 223,230,200,155 179,210,150,70 180,202,166,124 137,184,133,75 130,169,102,27 167,196,62,58" : "234,19,36,43 236,26,46,60 236,30,60,72 237,44,76,92 23,24,66,64 23,34,95,90 30,46,134,123 36,64,168,151 79,114,209,189 158,165,228,214 195,225,248,242 137,135,112,78 179,214,172,110 222,246,205,140 131,150,65,62 167,217,83,79"
  else few = light ? "37,206,211,204 30,20,80,73 36,32,112,102 96,75,175,155 97,190,236,224 33,220,172,100 31,196,62,58" : "30,8,14,16 90,70,84,88 36,30,130,125 96,125,220,200 97,240,248,246 33,190,140,70 93,250,215,140 31,205,70,66"
  basics = split(few, basic, " ")
  signs = split("▀ ▌ ▘ ▝ ▖ ▗ ▚ ▂ ▆", sign, " "); if (halves) signs = 2; split("▄ ▐ ▟ ▙ ▜ ▛ ▞", other, " ")
  split("1 1 1 2 3 4 1 6 5", one_, " "); split("2 3 0 0 0 0 4 0 -1", two_, " "); split("8 8 4 4 4 4 8 4 12", count, " ")     # Which parts have ink.
  bold = "\033[1m"; plain = "\033[0m"; accent = "\033[" (depth == 24 ? "38;2;50;160;136" : depth == 8 ? "38;5;72" : 36) "m"; muted = "\033[" (depth == 24 ? "38;2;125;139;143" : depth == 8 ? "38;5;102" : 90) "m"
  # The hall in the size that fits.
  total = int(size/1e6+.5); blocks = 4*up(total/4); if (blocks < 4) blocks = 4; hung = -1; storeys = up(blocks/38); room = 4*storeys; reach = 7*2.75-1.5+.8
  step = .036; setup(); room_for_it()
}
{
  # Time: the fine clock of a new Bash, or the seconds of an old one divided by the frames in them.
  if ($2 > 0) { if (!started) started = $2; now = $2-started }
  else { if ($1 != second) { if (counted++ > 1) step = .5*step+.5/frames; second = $1; frames = 0 } frames++; now += step }
  if ($6 != "0x0" && $6 != window || $7) {        # Another window, or the program goes on after Ctrl+Z: then the picture comes again below.
    if (window != "") { if (!$7) printf "\033[%dA\033[J", drawn+1; split($6, seen_, "x"); if (seen_[1]) { columns = seen_[2]-1; lines = seen_[1]-5; if (lines > 34) lines = 34 }
      setup(); room_for_it(); whole = 1 }
    window = $6 }
  if (columns < 55 || lines < 12) { print "." > back; fflush(back); next }
  bytes = $3; phase = $4; share = $5+0; gsub("_", " ", phase)
  if (phase != "Downloading" && phase != "failed" && !lost) bytes = size
  if (now >= mark+.5) { if (marks > 9) for (n = 1; n < 10; n++) { when[n-1] = when[n]; got[n-1] = got[n] } else marks++
    when[marks-1] = mark = now; got[marks-1] = bytes; speed = now > when[0] ? (bytes-got[0])/(now-when[0]) : 0; if (marks > 9) marks = 10 }
  while (!lost && landed < blocks && landed < int(bytes/size*blocks+.000001)) { at[landed] = landed == hung ? now-.42*sqrt(1-hung_at/(high/tall+1)) : now
    if (landed && at[landed-1]+1/45 > at[landed]) at[landed] = at[landed-1]+1/45; landed++ }
  if (phase == "Unpacking" && opened < share) { opened += share-opened > .06 ? .06 : share-opened; whole = 1 }
  if (phase == "Unpacked" && opened < 1) { opened += 1-opened > .06 ? .06 : 1-opened; whole = 1 }
  if (phase == "end" && !lost) { opened = 1; whole = 1; settled = fallen = landed = blocks }
  while (fallen < landed && now >= at[fallen]+.42) fallen++
  if (phase == "failed" && !lost) { lost = now; landed = fallen }
  if (lost) {
    for (n = 0; n < high; n++) line[n] = empty
    for (n = 0; n < servers; n++) plate(n, now)
    for (n = 0; n < fallen; n += 4) for (k = 3; k >= 0; k--) if (n+k < fallen) lose(n+k, now)
  } else if (int((fallen+room-1)/room) != used || whole) {        # The part that stands still: servers with work, and all blocks at rest.
    used = int((fallen+room-1)/room); for (n = 0; n < high; n++) line[n] = empty
    for (n = 0; n < used; n++) plate(n, now)
    for (n = 0; n < settled; n += 4) for (k = 3; k >= 0; k--) if (n+k < settled) cube(n+k, 0, tone(n+k))
    for (n = 0; n < high; n++) base[n] = line[n]
    whole = 0
  } else for (n = 0; n < high; n++) line[n] = base[n]
  if (!lost && settled < fallen && now >= at[settled]+.92) { while (settled < fallen && now >= at[settled]+.92) { layer(settled, settled, 0, now); settled++ } for (n = 0; n < high; n++) base[n] = line[n] }
  if (!lost) for (n = servers-1; n >= used; n--) plate(n, now)
  for (n = lost ? fallen : settled; n < fallen; n++) layer(n, fallen, 0, now)
  for (n = fallen; n < landed && now >= at[n]; n++) { x = (now-at[n])/.42; layer(n, fallen, (1-x*x)*(high/tall+1), now) }
  if (!lost && landed < blocks && now > (landed ? at[landed-1] : -1)+.35) {        # The megabyte that is on its way fills with its bytes, and falls from there.
    x = bytes/size*blocks-landed; if (x > 0) { y = (now-(landed ? at[landed-1] : -1)-.35)/.3; if (y > 1) y = 1; hang(landed, x, y, now) } }
  frame = "\033[?2026h\033[?25l\033[?7l\r\033[" drawn "A" picture() "\r\n" (lost ? "\033[K" : caption(phase == "end" ? "Unpacked" : phase, share, now)) "\r\n\033[?7h\033[?25h\033[?2026l"
  printf "%s", frame; fflush(); print "." > back; fflush(back)
}
function hang(n, share, seen, now,   k, x, y, z, i, light, names) {
  k = n%room; x = X[int(n/room)]+k%2; y = Y[int(n/room)]+int(k%4/2); z = int(k/4)
  hung_at = (ground-rise*(x+y+2))/tall-1.1-z; if (hung_at > 1.2) hung_at = 1.2; if (hung_at < .4) hung_at = .4       # Over its place, and all of it to be seen.
  hung_at += .08*sin(now*2.4)+(1-seen)^2; hung = n
  k = -(rise*(x+y)+tall*(hung_at+z)); x = middle+round(right*(x-y)); y = ground+round(k); k = int(8*share+.5)
  split("top side front", names, " "); split("1 .62 .85", light, " "); for (i = 1; i < 4; i++) fill("cube" names[i], x, y, letter("floor", light[i]))
  split(".85 .42 .6", light, " "); if (k) for (i = 1; i < 4; i++) fill("part" k names[i], x, y, letter("block", light[i]))
}
END { print drawn+1, now, window > clock }
