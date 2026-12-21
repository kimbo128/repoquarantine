"use strict";

const http = require("node:http");

function createApp() {
  return http.createServer((request, response) => {
    if (request.method === "GET" && request.url === "/health") {
      response.writeHead(200, { "content-type": "text/plain" });
      response.end("ok");
      return;
    }
    if (request.method === "GET" && request.url === "/api/package") {
      response.writeHead(200, { "content-type": "application/json" });
      response.end(JSON.stringify({ name: "repoquarantine-fixture", synthetic: true }));
      return;
    }
    response.writeHead(404, { "content-type": "application/json" });
    response.end(JSON.stringify({ error: "not found" }));
  });
}

if (require.main === module) {
  const port = Number(process.env.PORT || 3000);
  createApp().listen(port, "127.0.0.1", () => {
    console.log(`fixture listening on 127.0.0.1:${port}`);
  });
}

module.exports = { createApp };
