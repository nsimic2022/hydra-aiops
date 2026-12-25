<script>
  // INVESTIGATION: free questions to the AI
  import Chat from "./chat/Chat.svelte";
  import { ChatModel } from "./lib/chat.svelte.js";
  const chat = new ChatModel({ suggestions: [
    "What happened in the last hour? Summarise the open incidents.",
    "Show the last 10 error logs and which hosts sent them",
    "Which hosts had the most alerts this week?",
    "Which log sources went silent today?",
  ] });
</script>

<div id="main-chat"><Chat {chat} /></div>
