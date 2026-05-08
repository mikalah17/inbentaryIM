import java.sql.*;
import org.mindrot.jbcrypt.BCrypt;
import java.io.FileWriter;
import java.io.IOException;

public class Main {
    private static final String URL = "jdbc:mysql://127.0.0.1:3306/inbentary";
    private static final String USER = "root";
    private static final String PASS = ""; 

    public static void main(String[] args) {
        if (args.length < 1) {
            System.out.println("Error: Command required. Type /help for assistance.");
            return;
        }

        String action = args[0].toLowerCase();

        try (Connection conn = DriverManager.getConnection(URL, USER, PASS)) {
            switch (action) {
                case "/help":
                    printHelp();
                    break;
                case "delete":
                    if (args.length < 2) System.out.println("Usage: delete [id]");
                    else deleteProduct(conn, args[1]);
                    break;
                case "recover":
                    if (args.length < 3) System.out.println("Usage: recover [user] [password]");
                    else resetPassword(conn, args[1], args[2]);
                    break;
                case "role":
                    if (args.length < 3) System.out.println("Usage: role [user] [admin/staff]");
                    else changeRole(conn, args[1], args[2]);
                    break;
                case "report":
                    if (args.length < 2) System.out.println("Usage: report [stock/low/sales/aging]");
                    else generateReport(conn, args[1].toLowerCase());
                    break;
                default:
                    System.out.println("Unknown command. Type /help.");
            }
        } catch (Exception e) {
            System.out.println("System Error: " + e.getMessage());
        }
    }

    private static void logAction(Connection conn, String module, String actionDetails) {
        String sql = "INSERT INTO audit (user_id, module_name, action_details, timestamp) VALUES (?, ?, ?, NOW())";
        try (PreparedStatement pstmt = conn.prepareStatement(sql)) {
            pstmt.setNull(1, java.sql.Types.INTEGER); 
            pstmt.setString(2, module);
            pstmt.setString(3, actionDetails);
            pstmt.executeUpdate();
        } catch (SQLException e) {
            System.err.println("Audit Log Failed: " + e.getMessage());
        }
    }

    private static void printHelp() {
        System.out.println("--- inBENTAry CLI HELP MENU ---");
        System.out.println("1. delete [ID]          -> Remove product and logs.");
        System.out.println("2. recover [user] [pw]  -> Reset user password.");
        System.out.println("3. role [user] [role]   -> Change user level (admin/staff).");
        System.out.println("4. report stock         -> Full inventory stock list.");
        System.out.println("5. report low           -> Items below low-stock threshold.");
        System.out.println("6. report sales         -> Total revenue and profit per item.");
        System.out.println("7. report aging         -> Products with no sales recorded.");
        System.out.println("8. /help                -> Show this menu.");
        System.out.println("-------------------------------");
    }

    private static void generateReport(Connection conn, String type) throws SQLException, IOException {
        String fileName = "inventory_" + type + "_report.txt";
        String sql = "";
        String header = "";

        switch (type) {
            case "stock":
                sql = "SELECT product_name, stock_quantity FROM products";
                header = "FULL STOCK REPORT";
                break;
            case "low":
                sql = "SELECT product_name, stock_quantity FROM products WHERE stock_quantity <= low_stock_threshold";
                header = "LOW STOCK ALERT REPORT";
                break;
            case "sales":
                sql = "SELECT p.product_name, SUM(td.quantity), SUM(td.profit) " +
                      "FROM transactions_details td JOIN products p ON td.product_id = p.product_id " +
                      "GROUP BY p.product_id";
                header = "SALES PERFORMANCE REPORT";
                break;
            case "aging":
                sql = "SELECT product_name, stock_quantity FROM products WHERE product_id NOT IN (SELECT product_id FROM transactions_details)";
                header = "STAGNANT INVENTORY REPORT";
                break;
            default:
                System.out.println("Invalid report type. Use: stock, low, sales, or aging.");
                return;
        }

        try (Statement stmt = conn.createStatement(); ResultSet rs = stmt.executeQuery(sql); FileWriter writer = new FileWriter(fileName)) {
            writer.write(header + "\nGenerated on: " + new java.util.Date() + "\n==============================\n");
            boolean hasData = false;
            while (rs.next()) {
                hasData = true;
                if (type.equals("sales")) {
                    writer.write(String.format("%-20s | Units Sold: %d | Profit: P%.2f\n", rs.getString(1), rs.getInt(2), rs.getDouble(3)));
                } else {
                    writer.write(String.format("%-20s : %d units\n", rs.getString(1), rs.getInt(2)));
                }
            }
            if (!hasData) writer.write("No records found for this category.\n");
            System.out.println("SUCCESS: Report saved to " + fileName);
            logAction(conn, "Report", "CLI generated " + type + " report");
        }
    }

    private static void deleteProduct(Connection conn, String id) throws SQLException {
        String deleteLogsSql = "DELETE FROM inventory_logs WHERE product_id = ?";
        PreparedStatement pstmtLogs = conn.prepareStatement(deleteLogsSql);
        pstmtLogs.setInt(1, Integer.parseInt(id));
        pstmtLogs.executeUpdate();

        String deleteProductSql = "DELETE FROM products WHERE product_id = ?";
        PreparedStatement pstmtProd = conn.prepareStatement(deleteProductSql);
        pstmtProd.setInt(1, Integer.parseInt(id));
        
        if (pstmtProd.executeUpdate() > 0) {
            System.out.println("SUCCESS: Product " + id + " and related logs deleted.");
            logAction(conn, "Product", "CLI deleted Product ID " + id);
        } else {
            System.out.println("ERROR: Product ID " + id + " not found.");
        }
    }

    private static void resetPassword(Connection conn, String user, String newPass) throws SQLException {
        String hashed = BCrypt.hashpw(newPass, BCrypt.gensalt());
        String sql = "UPDATE users SET password = ? WHERE username = ?";
        PreparedStatement pstmt = conn.prepareStatement(sql);
        pstmt.setString(1, hashed);
        pstmt.setString(2, user);
        if (pstmt.executeUpdate() > 0) {
            System.out.println("SUCCESS: Password reset for " + user);
            logAction(conn, "Auth", "CLI reset password for " + user);
        } else {
            System.out.println("ERROR: User not found.");
        }
    }

    private static void changeRole(Connection conn, String user, String role) throws SQLException {
        String sql = "UPDATE users SET role = ? WHERE username = ?";
        PreparedStatement pstmt = conn.prepareStatement(sql);
        pstmt.setString(1, role.toLowerCase());
        pstmt.setString(2, user);
        if (pstmt.executeUpdate() > 0) {
            System.out.println("SUCCESS: " + user + " role changed to " + role);
            logAction(conn, "User Management", "CLI changed role for " + user);
        } else {
            System.out.println("ERROR: User not found.");
        }
    }
}