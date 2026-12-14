// Bienvenida del panel: se abre sola la primera vez que cada persona entra en
// ese navegador, y cada vez que toca Ayuda. No guarda nada en el servidor.
(function () {
  var d = document.getElementById("bienvenida");
  if (!d || typeof d.showModal !== "function") return;
  var clave = "max-panel-bienvenida-v1-" + (d.getAttribute("data-usuario") || "");
  function abrir() { if (!d.open) d.showModal(); }
  var botones = document.querySelectorAll("[data-abrir-bienvenida]");
  for (var i = 0; i < botones.length; i++) botones[i].addEventListener("click", abrir);
  d.addEventListener("close", function () {
    try { localStorage.setItem(clave, "1"); } catch (e) { /* modo privado */ }
  });
  var visto = false;
  try { visto = localStorage.getItem(clave) === "1"; } catch (e) { visto = true; }
  if (!visto) abrir();
})();
