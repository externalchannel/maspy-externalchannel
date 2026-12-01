import cartago.Artifact;
import cartago.OPERATION;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/** Queries BrasilAPI's CEP (Brazilian ZIP code) endpoint and signals the state found. */
public class BrasilApiCepClient extends Artifact {

    @OPERATION
    public void lookupZip(String zip) {
        try {
            String cleanZip = zip.replaceAll("\\D", "");

            if (!cleanZip.matches("\\d{8}")) {
                signal("zip_error", "Invalid ZIP code. Use 8 digits.");
                return;
            }

            String endpoint = "https://brasilapi.com.br/api/cep/v1/" + cleanZip;
            URL url = new URL(endpoint);

            HttpURLConnection con = (HttpURLConnection) url.openConnection();
            con.setRequestMethod("GET");
            con.setConnectTimeout(5000);
            con.setReadTimeout(5000);

            int status = con.getResponseCode();

            if (status != 200) {
                signal("zip_error", "HTTP " + status + " when querying the API.");
                return;
            }

            BufferedReader in = new BufferedReader(
                new InputStreamReader(con.getInputStream(), StandardCharsets.UTF_8)
            );

            StringBuilder response = new StringBuilder();
            String line;

            while ((line = in.readLine()) != null) {
                response.append(line);
            }

            in.close();
            con.disconnect();

            String json = response.toString();

            String state = extract(json, "state");

            if (state == null || state.isBlank()) {
                signal("zip_error", "Could not extract the state from the response.");
                return;
            }

            signal("zip_result", cleanZip, state);

        } catch (Exception e) {
            signal("zip_error", e.getMessage());
        }
    }

    private String extract(String json, String key) {
        String target = "\"" + key + "\":";
        int start = json.indexOf(target);

        if (start == -1) {
            return "";
        }

        start = json.indexOf("\"", start + target.length());
        if (start == -1) {
            return "";
        }

        int end = json.indexOf("\"", start + 1);
        if (end == -1) {
            return "";
        }

        return json.substring(start + 1, end);
    }
}
