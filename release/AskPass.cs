using System;

internal static class AskPass
{
    // OpenSSH invokes this helper with the prompt as its only argument.
    static int Main(string[] args)
    {
        if (args.Length != 1 || !args[0].TrimEnd().EndsWith("password:", StringComparison.OrdinalIgnoreCase))
            return 1;
        string password = Environment.GetEnvironmentVariable("RGBD_SSH_PASSWORD");
        if (String.IsNullOrEmpty(password)) return 1;
        Console.WriteLine(password);
        return 0;
    }
}
