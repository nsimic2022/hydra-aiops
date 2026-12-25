<script>
  // A button that needs a second click within 5 s (delete, dismiss, restore…)
  let { label, confirm, title = "", cls = "act-btn", onconfirm, disabled = false } = $props();
  let armed = $state(false);
  let timer = null;
  function click(ev) {
    ev.stopPropagation();
    if (!armed) {
      armed = true;
      timer = setTimeout(() => (armed = false), 5000);
      return;
    }
    clearTimeout(timer);
    armed = false;
    onconfirm();
  }
</script>

<button type="button" class={[cls, { danger: armed }]} {title} {disabled} onclick={click}>{armed ? confirm : label}</button>
